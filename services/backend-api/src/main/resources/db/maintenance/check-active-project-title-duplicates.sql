SELECT user_id, array_agg(id ORDER BY id) AS project_ids, count(*) AS duplicate_count
FROM projects
WHERE deleted_at IS NULL
GROUP BY user_id, title COLLATE "C"
HAVING count(*) > 1
ORDER BY user_id, min(id);
