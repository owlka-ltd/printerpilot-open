"""The kept-print disk floor (print_files.MIN_FREE_BYTES, 20 GB) can be lowered by PRINTERPILOT_PRINT_FILES_MIN_FREE_GB, and
only by a sane positive number. The made-up workshop sets it so the Mac sweep does not depend on how full the Mac running it
is (under 20 GB free, the workshop hub kept nothing and "open the kept print in Make" failed on every branch).

MUTATION: make min_free_bytes_from_env ignore the variable -> the 0.5 GB case fails; drop the `gb <= 0` guard -> "0" and
"-3" give a floor of nothing, red; drop the server wiring -> test_server_hands_the_floor_to_print_files fails."""
from __future__ import annotations

import inspect

from printerpilot_hub import print_files, server

GB = 1024 * 1024 * 1024


def test_unset_keeps_the_real_20_gb_floor():
    assert print_files.min_free_bytes_from_env({}) == print_files.MIN_FREE_BYTES == 20 * GB


def test_a_positive_number_of_gb_sets_the_floor():
    assert print_files.min_free_bytes_from_env({"PRINTERPILOT_PRINT_FILES_MIN_FREE_GB": "0.5"}) == GB // 2
    assert print_files.min_free_bytes_from_env({"PRINTERPILOT_PRINT_FILES_MIN_FREE_GB": "40"}) == 40 * GB


def test_nonsense_is_ignored_never_a_floor_of_nothing():
    for raw in ("", "0", "-3", "abc", "nan", "inf"):
        assert print_files.min_free_bytes_from_env({"PRINTERPILOT_PRINT_FILES_MIN_FREE_GB": raw}) == 20 * GB, raw


def test_server_hands_the_floor_to_print_files():
    assert "min_free_bytes=print_files_mod.min_free_bytes_from_env()" in inspect.getsource(server._print_files)
