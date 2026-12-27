"""Short Mandarin turns can be sensitive to the placement of an audio boundary."""

import re
from collections import Counter

import numpy as np


def windows(data: np.ndarray):
    """Only vary silence, without trimming or altering any speech samples."""
    if len(data) > int(2.6 * 16000):
        return [data]
    return [data, np.pad(data, (256, 1024)), np.pad(data, (3200, 3200))]


def consensus(texts):
    """Keep an original transcript supported by a strict majority.

    Don't vote away a possible negation. An uncertain result asks the user to
    repeat, without entering the navigation command queue.
    """
    if not texts:
        return ""
    keys = [re.sub(r"[^\w]", "", text.lower()) for text in texts]
    best, count = Counter(keys).most_common(1)[0]
    if not best or count <= len(keys) / 2:
        return ""
    negatives = {bool(re.search(r"不|别|莫|勿|禁止|dont|never|not", key)) for key in keys if key}
    if len(negatives) > 1:
        return ""
    return texts[keys.index(best)].strip()
