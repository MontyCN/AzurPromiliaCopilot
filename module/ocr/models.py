import os
import threading
from functools import lru_cache

import numpy as np

from alasio.ext.cache import cached_property
from alasio.logger import logger

# Lines ctc_scores() goes through, and the result of the others
CTC_LINES = 100
CTC_NONE = -1e9


@lru_cache(maxsize=8)
def _encoded(decoder, lines):
    """
    Returns:
        tuple[np.ndarray, np.ndarray]: Per line the indices of its characters with a blank before, between and after
            them, filled up with blanks, and how many those are, 0 with a character the model does not know
    """
    size = 2 * max(map(len, lines)) + 1
    table, sizes = np.zeros((len(lines), size), np.int64), np.zeros(len(lines), np.int64)
    for row, line in enumerate(lines):
        indices = [decoder.dict.get(char) for char in line]
        if line and None not in indices:
            table[row, 1:2 * len(line):2] = indices
            sizes[row] = 2 * len(line) + 1
    return table, sizes


def ctc_scores(output, table, sizes):
    """
    The forward algorithm of CTC for many lines at once

    Args:
        output (np.ndarray): Likelihood of each character at each step, (steps, characters), the blank is 0
        table (np.ndarray): _encoded()
        sizes (np.ndarray): _encoded()

    Returns:
        np.ndarray: Logarithm of the likelihood of each line, CTC_NONE of one that is far from the best ones
    """
    result = np.full(len(table), CTC_NONE)
    # Each character has to be there at one step at least: only the lines that come best by that are gone through
    peaks = np.log(output.max(axis=0) + 1e-9)
    peaks[0] = 0.
    peaks = np.where(sizes > 0, peaks[table].sum(axis=1), CTC_NONE)
    rows = np.argsort(-peaks)[:CTC_LINES]
    rows = rows[sizes[rows] > 0]
    if not len(rows):
        return result
    result[rows] = _ctc_forward(np.log(output[:, table[rows]] + 1e-9), table[rows], sizes[rows])
    return result


def _ctc_forward(steps, table, sizes):
    low = CTC_NONE
    state = np.full(table.shape, low)
    state[:, :2] = steps[0, :, :2]
    # Past the blank between two characters, unless they are the same
    jump = np.zeros(table.shape, bool)
    jump[:, 3::2] = table[:, 3::2] != table[:, 1:-2:2]
    for step in steps[1:]:
        moved = np.logaddexp(state, np.pad(state[:, :-1], ((0, 0), (1, 0)), constant_values=low))
        skipped = np.pad(state[:, :-2], ((0, 0), (2, 0)), constant_values=low)
        state = np.logaddexp(moved, np.where(jump, skipped, low)) + step
    rows = np.arange(len(table))
    return np.logaddexp(state[rows, sizes - 1], state[rows, sizes - 2])


class OcrModel:
    """
    The OCR engine of the process, PP-OCR small models shipped inside the rapidocr wheel.
    Loaded on first use, a task that never reads text never loads it.
    """

    def __init__(self):
        self._lock = threading.Lock()

    @cached_property
    def engine(self):
        logger.info('Loading OCR model')
        # onnxruntime logs a harmless GPU discovery warning on boards without a DRM vendor file
        os.environ.setdefault('ORT_LOGGING_LEVEL', '3')
        import onnxruntime
        onnxruntime.set_default_logger_severity(3)
        from rapidocr import RapidOCR
        # More threads barely help the small models and steal CPU from the game on a single board device
        threads = 2
        return RapidOCR(params={
            'Global.use_cls': False,
            'Global.log_level': 'error',
            'Global.max_side_len': 2000,
            'Global.text_score': 0.4,
            'Det.limit_type': 'max',
            'Det.limit_side_len': 960,
            'EngineConfig.onnxruntime.intra_op_num_threads': threads,
            'EngineConfig.onnxruntime.inter_op_num_threads': 1,
        })

    def rec(self, image):
        """
        Recognize one text line

        Args:
            image (np.ndarray): RGB image of a single line

        Returns:
            tuple[str, float]: (text, score)
        """
        with self._lock:
            result = self.engine(image, use_det=False, use_cls=False, use_rec=True)
        txts = result.txts
        if not txts:
            return '', 0.
        return txts[0], float(result.scores[0])

    def rec_among(self, image, lines):
        """
        How well each of the lines fits a text line, the same model as rec(). rec() takes the best character at each
        place on its own: of a small 菇噜噜 it makes 菇哈哈, while no other name fits that picture nearly as well.

        Args:
            image (np.ndarray): RGB image of a single line
            lines (tuple[str, ...]): The lines it may be

        Returns:
            tuple[str, float, np.ndarray]: The text rec() reads, and the logarithm of the likelihood of that text and
                of each line
        """
        # The engine loads each model at its first use, and gives no way to its output but this one
        recognizer = self.engine._load_rec_model()
        height, width = image.shape[:2]
        _, model_height, model_width = recognizer.rec_image_shape[:3]
        batch = recognizer.resize_norm_img(image, max(model_width / model_height, width / height))[None]
        with self._lock:
            output = recognizer.session(batch.astype(np.float32))
        text = recognizer.postprocess_op(output)[0][0][0]
        own = ctc_scores(output[0], *_encoded(recognizer.postprocess_op, (text,)))[0] if text else CTC_NONE
        return text, float(own), ctc_scores(output[0], *_encoded(recognizer.postprocess_op, lines))

    def det_rec(self, image):
        """
        Detect text boxes and recognize them

        Args:
            image (np.ndarray): RGB image

        Returns:
            list[tuple[tuple[int, int, int, int], str, float]]: [(area, text, score), ...]
                area is (x1, y1, x2, y2) on the given image
        """
        with self._lock:
            result = self.engine(image, use_det=True, use_cls=False, use_rec=True)
        if result.boxes is None or result.txts is None:
            return []
        out = []
        for box, text, score in zip(result.boxes, result.txts, result.scores):
            xs = [float(p[0]) for p in box]
            ys = [float(p[1]) for p in box]
            area = (int(min(xs)), int(min(ys)), int(max(xs) + 0.5), int(max(ys) + 0.5))
            out.append((area, text, float(score)))
        return out


OCR_MODEL = OcrModel()
