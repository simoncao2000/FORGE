ALTER TABLE tasks ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS tasks_owner_select ON tasks;
CREATE POLICY tasks_owner_select ON tasks
    FOR SELECT
    USING (owner_id = COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user));

DROP POLICY IF EXISTS tasks_owner_insert ON tasks;
CREATE POLICY tasks_owner_insert ON tasks
    FOR INSERT
    WITH CHECK (owner_id = COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user));

DROP POLICY IF EXISTS tasks_owner_update ON tasks;
CREATE POLICY tasks_owner_update ON tasks
    FOR UPDATE
    USING (owner_id = COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user))
    WITH CHECK (owner_id = COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user));

DROP POLICY IF EXISTS tasks_owner_delete ON tasks;
CREATE POLICY tasks_owner_delete ON tasks
    FOR DELETE
    USING (owner_id = COALESCE(NULLIF(current_setting('app.current_user', true), ''), current_user));
