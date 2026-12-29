import os
import unittest

os.environ["ES_INDEX"] = "lab01-excerpts-test"

from mcp_elastic.server import (  # noqa: E402
    Excerpt,
    elasticsearch_client,
    index_name,
    search_excerpt_records,
    update_excerpt_path,
    upsert_excerpt_records,
)


def sample(excerpt_id: str = "doc-1:1-2:aaaaaaaaaaaa", path: str = "data/courses/nlp-indexes.md") -> Excerpt:
    return Excerpt(
        excerpt_id=excerpt_id,
        document_id="doc-1",
        current_path=path,
        title="Учебный индекс выдержек",
        category="courses",
        text="Учебный индекс хранит выдержки, а не целые документы.",
        start_line=1,
        end_line=2,
        content_hash="a" * 64,
    )


class ElasticTests(unittest.TestCase):
    def test_invalid_excerpt_does_not_need_elasticsearch(self) -> None:
        excerpt = sample()
        excerpt.end_line = 1
        excerpt.start_line = 3
        result = upsert_excerpt_records([excerpt])
        self.assertEqual(result["error"]["type"], "invalid_excerpt")

    def test_upsert_is_idempotent_when_elasticsearch_is_up(self) -> None:
        probe = search_excerpt_records(document_id="doc-1")
        if not probe["ok"] and probe["error"]["type"] == "elasticsearch_unavailable":
            self.skipTest("Elasticsearch не запущен")
        excerpt = sample()
        first = upsert_excerpt_records([excerpt])
        second = upsert_excerpt_records([excerpt])
        self.assertTrue(first["ok"] and second["ok"])
        found = search_excerpt_records(query="выдержки", document_id="doc-1")
        ids = [hit["excerpt_id"] for hit in found["data"]["hits"]]
        self.assertEqual(ids.count(excerpt.excerpt_id), 1)
        updated = update_excerpt_path("doc-1", "data/courses/moved.md")
        self.assertTrue(updated["ok"])
        again = search_excerpt_records(document_id="doc-1")
        self.assertEqual(again["data"]["hits"][0]["current_path"], "data/courses/moved.md")
        elasticsearch_client().indices.delete(index=index_name())


if __name__ == "__main__":
    unittest.main()
