"""prepare_bird_dump: removes exactly the OWNER TO lines, nothing inside COPY data, and fails closed."""
from __future__ import annotations

import pytest

from prepare_bird_dump import PrepareError, prepare
from test_scan_dump import HEADER

TWO_OWNERS = HEADER.replace(
    "CREATE SEQUENCE public.t_id_seq", "ALTER TABLE public.t_id_seq OWNER TO xiaolongli;\n\nCREATE SEQUENCE public.t_id_seq")


def run(tmp_path, text, **kw):
    src, dst = tmp_path / "in.sql", tmp_path / "out.sql"
    src.write_bytes(text.encode("utf-8"))
    return src, dst, prepare(src, dst, **kw)


def test_removes_only_owner_lines(tmp_path):
    src, dst, rep = run(tmp_path, TWO_OWNERS, expected_removed=2)
    out = dst.read_text(encoding="utf-8")
    assert "OWNER TO" not in out
    assert out == "".join(l for l in src.read_text(encoding="utf-8").splitlines(keepends=True)
                          if "OWNER TO xiaolongli" not in l)
    assert rep["removed_owner_to"]["count"] == 2
    assert rep["copy_rows"] == {"public.t": 2}


def test_owner_text_inside_copy_data_is_kept(tmp_path):
    text = TWO_OWNERS.replace("2\tbeta\n", "2\tbeta\nALTER TABLE public.t OWNER TO xiaolongli;\n")
    _, dst, rep = run(tmp_path, text, expected_removed=2)
    assert "ALTER TABLE public.t OWNER TO xiaolongli;" in dst.read_text(encoding="utf-8")
    assert rep["copy_rows"] == {"public.t": 3}


def test_wrong_count_fails_and_leaves_no_output(tmp_path):
    with pytest.raises(PrepareError):
        run(tmp_path, TWO_OWNERS, expected_removed=99)
    assert not (tmp_path / "out.sql").exists() and not (tmp_path / "out.sql.tmp").exists()


def test_other_owner_fails(tmp_path):
    with pytest.raises(PrepareError):
        run(tmp_path, HEADER.replace("OWNER TO xiaolongli", "OWNER TO postgres"), expected_removed=1)


def test_dangerous_source_is_refused(tmp_path):
    with pytest.raises(PrepareError, match="dangerous"):
        run(tmp_path, HEADER + "GRANT ALL ON public.t TO PUBLIC;\n", expected_removed=1)
    assert not (tmp_path / "out.sql").exists()
