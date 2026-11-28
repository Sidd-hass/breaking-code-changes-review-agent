diff --git a/migrations/versions/2026_11_28_orders_update.sql b/migrations/versions/2026_11_28_orders_update.sql
new file mode 100644
index 0000000..e69de29
--- /dev/null
+++ b/migrations/versions/2026_11_28_orders_update.sql
@@ -0,0 +1,12 @@
+-- Migration: Update orders schema
+
+-- HAZARD 1: Direct DROP COLUMN breaks V1 pods running during rollout
+ALTER TABLE orders DROP COLUMN user_email;
+
+-- HAZARD 2: NOT NULL without default fails on existing rows in production
+ALTER TABLE orders ADD COLUMN billing_account_id UUID NOT NULL;
+
+-- HAZARD 3: Non-concurrent index locks high-traffic orders table against writes
+CREATE INDEX idx_orders_status ON orders(status);
