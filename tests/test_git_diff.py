import os
import pytest
from src.git_diff import parse_unified_diff, extract_from_diff_file
from src.context_enricher import scan_heuristic_hazards, classify_file


SAMPLE_DIFF = """diff --git a/migrations/001_orders.sql b/migrations/001_orders.sql
new file mode 100644
index 0000000..1234567
--- /dev/null
+++ b/migrations/001_orders.sql
@@ -0,0 +1,5 @@
+ALTER TABLE orders DROP COLUMN user_email;
+ALTER TABLE orders ADD COLUMN billing_id INT NOT NULL;
+CREATE INDEX idx_status ON orders(status);
+os.environ["SECRET_KEY"]
+"""


def test_classify_file():
    assert classify_file("migrations/001.sql") == "DATABASE_MIGRATION"
    assert classify_file("src/api/routes.py") == "API_CONTRACT"
    assert classify_file("settings.py") == "CONFIGURATION_INFRA"
    assert classify_file("src/workers/tasks.py") == "STATE_OR_QUEUE"
    assert classify_file("tests/test_app.py") == "TEST"
    assert classify_file("src/services/billing.py") == "BUSINESS_LOGIC"


def test_parse_unified_diff():
    files = parse_unified_diff(SAMPLE_DIFF)
    assert len(files) == 1
    assert files[0].path == "migrations/001_orders.sql"
    assert files[0].additions == 5
    assert files[0].file_category == "DATABASE_MIGRATION"


def test_scan_heuristic_hazards():
    hazards = scan_heuristic_hazards(SAMPLE_DIFF)
    categories = [h["category"] for h in hazards]
    assert "DATABASE_MIGRATION_HAZARD" in categories
    assert "CONFIG_OR_ENV_MISSING" in categories


def test_extract_from_diff_file(tmp_path):
    p = tmp_path / "test.diff"
    p.write_text(SAMPLE_DIFF, encoding="utf-8")
    context = extract_from_diff_file(str(p), title="Sample PR")
    assert context.title == "Sample PR"
    assert len(context.changed_files) == 1
    assert context.total_additions == 5
