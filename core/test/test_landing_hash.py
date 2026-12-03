"""The column-by-column row join gives exactly the text (and so the hashes) the old row-wise join gave, so a warehouse
built before the speed-up is not reloaded."""

import hashlib

import numpy as np
import pandas as pd

from core.connect.landing import join_cols, row_hash


def _old_hash(df):
    cols = sorted(c for c in df.columns if not c.startswith("_"))
    joined = df[cols].fillna("").astype(str).agg("\x1f".join, axis=1)
    return joined.map(lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()[:24])


def test_row_hash_matches_the_row_wise_join():
    df = pd.DataFrame({"b": ["x", "", None, "ü ₹ $"], "a": ["1", "2", "3", np.nan], "_skip": ["q"] * 4,
                       "c": ["", "", "", ""]}, index=[5, 6, 7, 8])
    assert row_hash(df).tolist() == _old_hash(df).tolist()
    assert row_hash(df).index.tolist() == [5, 6, 7, 8]


def test_join_cols_matches_agg_for_keys():
    df = pd.DataFrame({"k1": ["a", "b"], "k2": ["1", "2"]}, dtype=str)
    assert join_cols(df, ["k1", "k2"]).tolist() == df[["k1", "k2"]].agg("\x1f".join, axis=1).tolist()


def test_empty_frame():
    df = pd.DataFrame({"a": pd.Series([], dtype=str)})
    assert row_hash(df).tolist() == []
