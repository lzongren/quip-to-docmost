from quip_to_docmost.quip.crawler import QuipCrawler, count_threads
from quip_to_docmost.quip.models import QuipFolder, QuipUser

FOLDERS = {
    "root": {
        "folder": {"id": "root", "title": "Private"},
        "children": [{"thread_id": "T1"}, {"folder_id": "sub"}],
    },
    "sub": {
        "folder": {"id": "sub", "title": "Subfolder"},
        "children": [{"thread_id": "T2"}],
    },
    "shared": {
        "folder": {"id": "shared", "title": "Shared"},
        "children": [{"thread_id": "T1"}, {"thread_id": "T3"}, {"restricted": True}],
    },
}


class FakeQuipClient:
    def get_authenticated_user(self) -> QuipUser:
        return QuipUser(
            id="U1", name="Alice", private_folder_id="root", shared_folder_ids=["shared"]
        )

    def get_folder(self, folder_id: str) -> QuipFolder:
        return QuipFolder.model_validate(FOLDERS[folder_id])


def test_crawl_builds_space_per_root_and_preserves_nesting():
    crawler = QuipCrawler(FakeQuipClient())
    plans = crawler.crawl()

    assert [p.name for p in plans] == ["Private", "Shared"]

    private = plans[0]
    assert private.root.thread_ids == ["T1"]
    assert [f.title for f in private.root.subfolders] == ["Subfolder"]
    assert private.root.subfolders[0].thread_ids == ["T2"]


def test_crawl_deduplicates_threads_across_spaces():
    crawler = QuipCrawler(FakeQuipClient())
    plans = crawler.crawl()

    shared = plans[1]
    # T1 already appeared under Private, so only T3 remains here.
    assert shared.root.thread_ids == ["T3"]


def test_count_threads_is_recursive():
    crawler = QuipCrawler(FakeQuipClient())
    plans = crawler.crawl()
    assert count_threads(plans[0].root) == 2  # T1 + T2
    assert crawler.user is not None and crawler.user.id == "U1"
