diff --git a/migrations/versions/2026_11_28_add_notes_concurrently.sql b/migrations/versions/2026_11_28_add_notes_concurrently.sql
new file mode 100644
index 0000000..f1e2d3c
--- /dev/null
+++ b/migrations/versions/2026_11_28_add_notes_concurrently.sql
@@ -0,0 +1,7 @@
+-- SAFE: Nullable column addition (does not break existing rows or V1 inserts)
+ALTER TABLE orders ADD COLUMN notes TEXT;
+
+-- SAFE: Concurrent index creation avoids table lock
+CREATE INDEX CONCURRENTLY idx_orders_notes ON orders(notes);
diff --git a/src/config.py b/src/config.py
index a1b2c3d..e4f5a6b 100644
--- a/src/config.py
+++ b/src/config.py
@@ -5,3 +5,4 @@ import os
 # SAFE: Environment lookup with safe default
 FEATURE_FLAG_NEW_UI = os.getenv("ENABLE_NEW_UI", "false").lower() == "true"
