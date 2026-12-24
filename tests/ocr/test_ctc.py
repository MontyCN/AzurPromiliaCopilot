"""The likelihood of a line in the output of the text model"""
import itertools

import numpy as np
import pytest

from module.ocr import models
from module.ocr.models import CTC_NONE, _encoded, ctc_scores



class DECODER:
    dict = {'blank': 0, 'a': 1, 'b': 2, 'c': 3}


def by_hand(output, line):
    """Every way through the steps that reads as the line"""
    total = 0.
    for way in itertools.product(range(output.shape[1]), repeat=len(output)):
        chars = [char for char, _ in itertools.groupby(way) if char]
        if chars == [DECODER.dict[char] for char in line]:
            total += np.prod([step[char] for step, char in zip(output, way)])
    return total


@pytest.mark.parametrize('line', ['a', 'ab', 'aa', 'aab', 'abc', 'cba'])
def test_scores(line):
    output = np.random.default_rng(3).dirichlet(np.ones(4), size=6)
    lines = ('b', line, 'x', '')
    scores = ctc_scores(output, *_encoded(DECODER, lines))
    assert np.exp(scores[1]) == pytest.approx(by_hand(output, line), rel=1e-4)
    # A character the model does not know, and nothing at all
    assert scores[2] == scores[3] == CTC_NONE


def test_only_the_best_lines_are_gone_through(monkeypatch):
    monkeypatch.setattr(models, 'CTC_LINES', 1)
    output = np.array([[.1, .8, .05, .05], [.1, .05, .8, .05]])
    scores = ctc_scores(output, *_encoded(DECODER, ('ab', 'ca')))
    assert scores[0] > -1 and scores[1] == CTC_NONE
