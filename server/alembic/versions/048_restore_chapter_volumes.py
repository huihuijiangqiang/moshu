"""Repair legacy backups whose chapters could not be reached in the sidebar."""

from alembic import op

revision = "048_restore_chapter_volumes"
down_revision = "047_outline_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Only repair active chapters that have no active volume of their own.
    # An empty book also needs a volume before the editor can add a chapter.
    op.execute(
        """
        WITH unfiled AS (
            SELECT c.id, c.project_id
            FROM chapters c
            LEFT JOIN volumes v ON v.project_id = c.project_id AND v.id = c.volume_id
                               AND v.deleted_at IS NULL
            WHERE c.deleted_at IS NULL AND v.id IS NULL
        ), targets AS (
            SELECT p.id AS project_id, COUNT(v.id) AS total, MAX(v.idx) AS last_idx,
                   (ARRAY_AGG(v.id ORDER BY v.idx DESC, v.id DESC))[1] AS last_id
            FROM projects p
            LEFT JOIN volumes v ON v.project_id = p.id AND v.deleted_at IS NULL
            GROUP BY p.id
            HAVING COUNT(v.id) = 0 OR p.id IN (SELECT project_id FROM unfiled)
        ), added AS (
            INSERT INTO volumes (id, project_id, title, idx, created_at, updated_at)
            SELECT 'v_' || LEFT(REPLACE(gen_random_uuid()::text, '-', ''), 24), project_id,
                   CASE WHEN total = 0 THEN '正文' ELSE '未分卷' END,
                   LEAST(COALESCE(last_idx, 0)::bigint + 1024, 2147483647), NOW(), NOW()
            FROM targets WHERE total < 100
            RETURNING id, project_id
        ), destinations AS (
            SELECT id, project_id FROM added
            UNION ALL
            SELECT last_id, project_id FROM targets WHERE total >= 100
        )
        UPDATE chapters c SET volume_id = d.id
        FROM unfiled u JOIN destinations d ON d.project_id = u.project_id
        WHERE c.id = u.id AND c.project_id = u.project_id
        """
    )


def downgrade() -> None:
    # Data-only repair. Restored volumes may now contain new chapters and are
    # valid on the previous schema. Never delete them during a rollback.
    pass
