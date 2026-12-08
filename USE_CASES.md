# Use Cases and Queries

Portfolio is a Flask + PostgreSQL app. Each account is either a **person** or an
**organization**, and each has a **profile**. Only people can follow, post,
comment, react, or join projects. These tables reference `person`.

User input is always passed as a `%s` parameter. Each request that writes data
runs in one transaction, which is rolled back on any error.

## Shared queries

**H1. Identify the logged-in user.** Nearly every use case runs this first.

```sql
SELECT person.id AS person_id, person.prof_id AS person_prof_id,
       organization.org_id, organization.prof_id AS org_prof_id
FROM account
LEFT JOIN person       ON person.account_id = account.account_id
LEFT JOIN organization ON organization.account_id = account.account_id
WHERE account.username = %s
```

Exactly one of `person_id` / `org_id` is non-null, which gives the account
type.

**H2. Load posts with comments and reactions.** Used by the feed and by
profiles. Three queries cover any number of posts:

```sql
-- posts, newest first; each post's media links collected into an array
SELECT p.person_id, p.post_id, p.text, p.datetime, pe.fname, pe.lname, pe.prof_id,
       COALESCE(array_agg(pm.media ORDER BY pm.media)
                FILTER (WHERE pm.media IS NOT NULL), '{}') AS media
FROM post p JOIN person pe ON pe.id = p.person_id
LEFT JOIN post_media pm ON pm.post_id = p.post_id
WHERE p.person_id = ANY(%s)
GROUP BY p.post_id, pe.id ORDER BY p.datetime DESC NULLS LAST;

-- comments on those posts, oldest first
SELECT c.comment_id, c.post_id, c.responder_id, c.text, c.datetime, pe.fname, pe.lname, pe.prof_id
FROM post_comment c JOIN person pe ON pe.id = c.responder_id
WHERE c.post_id = ANY(%s) ORDER BY c.datetime;

-- each person's current reaction to each post (their most recent row)
SELECT DISTINCT ON (post_id, reactor_id) post_id, reactor_id, value
FROM post_reaction WHERE post_id = ANY(%s)
ORDER BY post_id, reactor_id, datetime DESC;
```

Python groups the comments and reactions by post and counts likes and dislikes.

## A. Accounts

**A1. Register** (`POST /register`). Creates the login, the person or
organization, and an empty profile in one transaction.

```sql
SELECT * FROM account WHERE username = %s;   -- check the name isn't taken
INSERT INTO account (username, password_hash) VALUES (%s, %s) RETURNING account_id;
INSERT INTO person (account_id, fname, lname) VALUES (%s, %s, %s) RETURNING id;
--   or: INSERT INTO organization (account_id, title) VALUES (%s, %s) RETURNING org_id;
INSERT INTO profile (tagline) VALUES ('') RETURNING prof_id;
UPDATE person SET prof_id = %s WHERE id = %s;   -- or UPDATE organization ...
```

**A2. Log in** (`POST /login`). The password hash is checked in Python.

```sql
SELECT * FROM account WHERE username = %s
```

**A3. Landing page** (`GET /home`). Runs a query like H1, then
`SELECT * FROM person WHERE id = %s` (or `organization`). If a profile exists,
the user is redirected to it. Otherwise the page offers to create one.

## B. Profiles

**B1. Create profile** (`/profile/create`). Only needed for accounts that
have no profile yet. Runs H1, then the last two statements of A1.

**B2. View a profile** (`GET /profile/<prof_id>`). Runs H1, H2 (for the
profile owner's posts), and:

```sql
-- header: CASE gives the profile type; COALESCE gives the person's name or the org's title
SELECT profile.prof_id, profile.tagline,
       CASE WHEN person.id IS NOT NULL THEN 'person' ELSE 'organization' END AS prof_type,
       COALESCE(person.fname || ' ' || person.lname, organization.title) AS name,
       person.id AS person_id, organization.org_id
FROM profile
LEFT JOIN person ON person.prof_id = profile.prof_id
LEFT JOIN organization ON organization.prof_id = profile.prof_id
WHERE profile.prof_id = %s;

-- follower count, and whether the viewer follows this person
SELECT COUNT(*) FROM following WHERE follows_person_id = %s;
SELECT EXISTS (SELECT 1 FROM following WHERE person_id = %s AND follows_person_id = %s);

-- tags
SELECT tag.tag_id, tag.content FROM profile_tag JOIN tag USING (tag_id)
WHERE prof_id = %s ORDER BY content;
```

Three more queries load the rest of the page:

- **Contacts.** One `UNION ALL` query reads emails and phones from both
  person and organization tables (`person_email`, `org_email`,
  `person_phone`, `org_phone`). A second `UNION ALL` reads addresses from
  `person_address` and `org_address`. Only the half that matches the profile's
  owner returns rows.
- **Projects.** Joins `profile_project` → `project` → `project_member` →
  `person`, grouped by project. `json_agg(json_build_object(...))` builds each
  team list, with the lead first.
- **Memberships.** One `UNION ALL` query over `membership`. On a person's
  profile it lists their organizations; on an organization's profile it lists
  its members. `string_agg` joins each person's roles into one string.

**B3. Search profiles** (`GET /profile/profiles?name=&city=&tag=`). Runs two
queries: one over `person` + `person_address` and one over `organization` +
`org_address`. Each filter is written as `(%s = '' OR ...)`, so an empty box
matches everything. Matching uses case-insensitive `ILIKE`. Tags are checked
with a subquery:

```sql
... AND (%s = '' OR EXISTS (SELECT 1 FROM profile_tag JOIN tag USING (tag_id)
                            WHERE profile_tag.prof_id = profile.prof_id AND tag.content ILIKE %s))
```

**B4. Edit profile basics** (`/profile/edit`).

- **GET** runs H1 and loads the current values. It reads tagline/name/title
  from `profile` joined with `person` or `organization`, plus the user's
  emails, phones, addresses, and tags.
- **POST** saves the changes:

```sql
UPDATE profile SET tagline = %s WHERE prof_id = %s;
UPDATE person SET fname = %s, lname = %s WHERE id = %s;   -- or UPDATE organization SET title ...
```

**B5. Add, update, or delete contact info**
(`POST /profile/contact/<email|phone|address>/<add|update|delete>`). The table
name (for example, `person_email` or `org_email`) is chosen from constants in
the code, never from user input. These tables have no id column, so a row is
found by its primary key.

```sql
INSERT INTO person_email (person_id, email) VALUES (%s, %s);
UPDATE person_email SET email = %s WHERE person_id = %s AND email = %s;
DELETE FROM person_email WHERE person_id = %s AND email = %s;
```

If the user adds a duplicate, the database raises a unique-key violation, and
the app shows it as an error message.

**B6. Add a tag** (`POST /profile/tag/add`). Reuses an existing tag if one
matches (ignoring case).

```sql
SELECT tag_id FROM tag WHERE LOWER(content) = LOWER(%s);
INSERT INTO tag (content) VALUES (%s) RETURNING tag_id;   -- only if not found
INSERT INTO profile_tag (prof_id, tag_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;
```

**B7. Remove a tag** (`POST /profile/tag/remove/<tag_id>`). Unlinks the tag
from the profile. The tag itself stays.

```sql
DELETE FROM profile_tag WHERE prof_id = %s AND tag_id = %s
```

## C. Following

**C1. Follow or unfollow** (`POST /profile/follow/<prof_id>`). One button
switches between following and unfollowing a person.

```sql
SELECT person.id FROM profile JOIN person ON person.prof_id = profile.prof_id
WHERE profile.prof_id = %s;
SELECT EXISTS (SELECT 1 FROM following WHERE person_id = %s AND follows_person_id = %s);
DELETE FROM following WHERE person_id = %s AND follows_person_id = %s;              -- unfollow
INSERT INTO following (person_id, follows_person_id) VALUES (%s, %s) ON CONFLICT DO NOTHING;  -- follow
```

Following yourself is blocked in the app and by a `CHECK` constraint on the
table.

## D. Posts, Comments, Reactions

**D1. View feed** (`GET /feed`). Shows the user's own posts and the posts of
everyone they follow. Runs H1, then
`SELECT follows_person_id FROM following WHERE person_id = %s`, then H2 for
those people.

**D2. Create a post** (`POST /post/create`).

```sql
INSERT INTO post (person_id, text, datetime) VALUES (%s, %s, now()) RETURNING post_id;
INSERT INTO post_media (post_id, media) VALUES (%s, %s);   -- only if a link was given
```

**D3. Edit a post** (`/post/<id>/edit`). Only the post's author can edit it.
The post's media link is replaced, not added to.

```sql
SELECT post_id, person_id, text FROM post WHERE post_id = %s;   -- ownership check
SELECT media FROM post_media WHERE post_id = %s ORDER BY media LIMIT 1;   -- GET: fill the form
UPDATE post SET text = %s WHERE post_id = %s;
DELETE FROM post_media WHERE post_id = %s;
INSERT INTO post_media (post_id, media) VALUES (%s, %s);
```

**D4. Delete a post** (`POST /post/<id>/delete`). Runs the same ownership
check as D3. There is no `ON DELETE CASCADE`, so child rows are deleted first:

```sql
DELETE FROM comment_reaction WHERE post_id = %s;
DELETE FROM post_comment     WHERE post_id = %s;
DELETE FROM post_reaction    WHERE post_id = %s;
DELETE FROM post_media       WHERE post_id = %s;
DELETE FROM post             WHERE post_id = %s;
```

**D5. Comment** (`POST /post/<id>/comment`).

```sql
SELECT 1 FROM post WHERE post_id = %s;   -- 404 if missing
INSERT INTO post_comment (post_id, responder_id, text, datetime) VALUES (%s, %s, %s, now());
```

**D6. Delete a comment** (`POST /post/<id>/comment/<cid>/delete`). Only the
comment's author can delete it. A comment is identified by its composite key
`(comment_id, post_id)`.

```sql
SELECT responder_id FROM post_comment WHERE comment_id = %s AND post_id = %s;
DELETE FROM comment_reaction WHERE comment_id = %s AND post_id = %s;
DELETE FROM post_comment     WHERE comment_id = %s AND post_id = %s;
```

**D7. Like or dislike a post** (`POST /post/<id>/react`). `post_reaction`
keeps every click as a history, and the newest row is the person's current
reaction. Clicking the reaction you already have takes it back, which inserts
a row with the value `'none'`.

```sql
SELECT 1 FROM post WHERE post_id = %s;
SELECT value FROM post_reaction WHERE post_id = %s AND reactor_id = %s
ORDER BY datetime DESC LIMIT 1;
INSERT INTO post_reaction (post_id, reactor_id, value, datetime) VALUES (%s, %s, %s, now());
```

## E. Projects

Only people can create projects, and only members of a project's team can edit
or delete it. Each check returns a 404 if the project doesn't exist and a 403
if the user isn't allowed.

```sql
SELECT account.account_id, person.id FROM account JOIN person USING (account_id)
WHERE username = %s;                                            -- current person
SELECT 1 FROM project WHERE proj_id = %s;                       -- project exists?
SELECT member_id, is_lead FROM project_member WHERE proj_id = %s;   -- user is on the team?
```

**E1. Create a project** (`/project/create`). The GET page lists everyone for
the team picker: `SELECT fname, lname, account_id, id FROM person ORDER BY lname, fname`.
On submit:

```sql
INSERT INTO project (title, descr) VALUES (%s, %s) RETURNING proj_id;
INSERT INTO project_member (proj_id, member_id, is_lead) VALUES (%s, %s, %s);  -- once per member
INSERT INTO profile_project (prof_id, proj_id)     -- show the project on each member's profile
SELECT prof_id, %s FROM person WHERE id = ANY(%s) AND prof_id IS NOT NULL ON CONFLICT DO NOTHING;
```

**E2. Edit a project** (`/project/<id>/edit`). Loads the project with
`SELECT proj_id, title, descr FROM project WHERE proj_id = %s`. On submit, it
updates the project and rebuilds the team. Organizations' links to the project
are kept.

```sql
UPDATE project SET title = %s, descr = %s WHERE proj_id = %s;
DELETE FROM project_member WHERE proj_id = %s;
DELETE FROM profile_project WHERE proj_id = %s
  AND prof_id IN (SELECT prof_id FROM person WHERE prof_id IS NOT NULL);
-- then the same project_member / profile_project inserts as E1
```

**E3. Delete a project** (`POST /project/<id>/delete`). Child rows are
deleted first.

```sql
DELETE FROM project_member  WHERE proj_id = %s;
DELETE FROM profile_project WHERE proj_id = %s;
DELETE FROM project         WHERE proj_id = %s;
```
