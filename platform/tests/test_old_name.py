"""옛 제품 이름이 남지 않았는지 본다 (P88 7절). 1.0.0 이 나온 뒤 지우는 전환 검사다.

이 저장소가 추적하는 파일의 경로와 글 내용을 본다. 그림 같은 바이너리는 내용을 읽지 않는다.
"""

from __future__ import annotations

from tests.helpers.consts import REPO
from tests.helpers.old_name import hits, text_of
from tests.helpers.repo import repo_files, shared_repo_files


def test_no_tracked_file_names_the_old_product() -> None:
    bad = []
    for rel in sorted(set(repo_files()) - set(shared_repo_files())):
        if hits(rel):
            bad.append(rel + " (경로)")
        elif not (REPO / rel).is_symlink():
            text = text_of(rel)
            if text is not None and hits(text):
                bad.append(rel)
    assert not bad, f"옛 이름이 남은 파일 {len(bad)}개: {bad[:40]}"
