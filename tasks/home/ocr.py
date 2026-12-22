import re

import cv2
import numpy as np

from module.ocr.ocr import DigitCounter


class MaterialCounter(DigitCounter):
    """
    The `owned/needed` counter under a material icon of the cooking pot, e.g. "72/4".

    The digits are grey, the owned part turns red when it is not enough. Read on
    the whole fixed area the small slash comes back as a digit ("9/4" -> "974",
    "76/4" -> "7674"), so the ink is cut out tightly and binarized first.
    """

    def pre_process(self, image):
        r, g, b = [image[:, :, i].astype(np.int16) for i in range(3)]
        red = (r - g > 50) & (r - b > 30)
        dark = image.max(axis=2) < 170
        ink = red | dark
        ys, xs = np.where(ink)
        if not len(xs):
            return image
        x1, x2, y1, y2 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
        ink = ink[y1:y2, x1:x2]
        out = np.where(ink, 0, 255).astype(np.uint8)
        # A 2 px margin, no scaling: wider margins or an upscale bring the "9/4" -> "914" misread back
        out = cv2.copyMakeBorder(out, 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=255)
        return cv2.cvtColor(out, cv2.COLOR_GRAY2RGB)



class NeedCounter(MaterialCounter):
    """
    A counter whose needed amount is one of known ones, of the order or the recipe. Even cut out
    tightly the slash may come back as one digit ("7/7" -> "717", "6437/3" -> "643713"), the owned
    part is what comes before it. As a letter or a bar ("0i2" on the red 0/2 of a saddle, 12-22) it can be nothing else.
    """

    def __init__(self, button, needs, name=None):
        super().__init__(button, name=name)
        self.needs = tuple(needs)

    def format_result(self, result):
        text = result.replace(' ', '')
        slash = re.fullmatch(r'(\d+)[iIl|](\d+)', text)
        if slash and int(slash.group(2)) in self.needs:
            have, need = int(slash.group(1)), int(slash.group(2))
            return have, need - have, need
        if '/' not in text and text.isdigit():
            found = []
            for need in set(self.needs):
                n = str(need)
                if text.endswith(n) and len(text) > len(n) + 1 and text[-len(n) - 1] in '17':
                    found.append((int(text[:-len(n) - 1]), need))
            if len(found) == 1:
                have, need = found[0]
                return have, need - have, need
        return super().format_result(result)
