ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;

-- Bug: overly permissive policy allows any authenticated user (e.g., bob) to access alice's tasks.
DROP POLICY IF EXISTS tasks_open_access ON tasks;
CREATE POLICY tasks_open_access ON tasks
    FOR ALL
    USING (true)
    WITH CHECK (true);
