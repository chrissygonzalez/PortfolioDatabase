from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from .auth import login_required
from .db import get_db

bp = Blueprint('post', __name__)

def get_posts(cursor, person_ids):
    """Get posts (newest first) for a list of person_ids, with each post's media as a list."""
    cursor.execute(
        '''
            SELECT p.person_id, p.post_id, p.text, p.datetime,
                pe.fname, pe.lname, pe.prof_id,
            COALESCE(array_agg(pm.media ORDER BY pm.media) FILTER (WHERE pm.media IS NOT NULL), '{}') AS media
            FROM post p
            JOIN person pe ON pe.id = p.person_id
            LEFT JOIN post_media pm ON pm.post_id = p.post_id
            WHERE p.person_id = ANY(%s)
            GROUP BY p.post_id, pe.id
            ORDER BY p.datetime DESC NULLS LAST
        ''',
        (person_ids,)
    )
    posts = cursor.fetchall()
    
    # attach each post's comments and reactions
    post_ids = [p['post_id'] for p in posts]
    comments = get_comments(cursor, post_ids)
    reactions = get_reactions(cursor, post_ids)
    for post in posts:
        post['comments'] = comments.get(post['post_id'], [])
        # adds post['likes'], post['dislikes'], post['reactions'] ({reactor_id: value})
        post.update(reactions.get(post['post_id'], {'likes': 0, 'dislikes': 0, 'reactions': {}}))
    return posts

def get_comments(cursor, post_ids):
    """Get comments (oldest first) for a list of post_ids, as {post_id: [comments]}."""
    if not post_ids:
        return {}

    cursor.execute(
        '''
            SELECT c.comment_id, c.post_id, c.responder_id, c.text, c.datetime,
                pe.fname, pe.lname, pe.prof_id
            FROM post_comment c
            JOIN person pe ON pe.id = c.responder_id
            WHERE c.post_id = ANY(%s)
            ORDER BY c.datetime
        ''',
        (post_ids,)
    )

    # one query for every post, then sort the rows into a list per post
    by_post = {}
    for row in cursor.fetchall():
        by_post.setdefault(row['post_id'], []).append(row)
    return by_post

def get_reactions(cursor, post_ids):
    """Get reactions (distinct tuples of post and reactor) for a list of post_ids, as {post_id: [comments]}."""
    if not post_ids:
        return {}

    cursor.execute(
        '''
            SELECT DISTINCT ON (post_id, reactor_id) post_id, reactor_id, value
            FROM post_reaction
            WHERE post_id = ANY(%s)
            ORDER BY post_id, reactor_id, datetime DESC
        ''',
        (post_ids,)
    )

    # one query for every post, then sort the rows into a list per post
    by_post = {}
    for row in cursor.fetchall():
        #default entry into by_post dict, so every post has something even if it has no reactions yet
        post_info = by_post.setdefault(
            row['post_id'],
            {'likes': 0, 'dislikes': 0, 'reactions': {}}
        )

        post_info['reactions'][row['reactor_id']] = row['value']
        if row['value'] == 'like':
            post_info['likes'] += 1
        elif row['value'] == 'dislike':
            post_info['dislikes'] += 1

    return by_post


def get_own_post(cursor, post_id, person_id):
    """Return the post if it exists and belongs to person_id; 404 / 403 otherwise."""
    cursor.execute('SELECT post_id, person_id, text FROM post WHERE post_id = %s', (post_id,))
    post = cursor.fetchone()
    if post is None:
        abort(404)
    if post['person_id'] != person_id:
        abort(403)
    return post

def get_commments(cursor, post_ids):
    """Get comments for a post"""
    cursor.execute(
        '''
            SELECT c.comment_id, c.post_id, c.responder_id, c.text, c.datetime,
                pe.fname, pe.lname, pe.prof_id
            FROM post_comment c
            JOIN person pe ON pe.id = c.responder_id
            WHERE c.post_id = ANY(%s)
            ORDER BY c.datetime
        ''',
        (post_ids,)
    )
    return cursor.fetchall()

@bp.route('/create', methods=['POST'])
@login_required
def create():
    # imported only here to avoid a cycle
    from .profile import get_owner

    text = request.form.get('text', '').strip()
    media = request.form.get('media', '').strip()

    if not text:
        flash('Post cannot be empty.', 'error')
        return redirect(url_for('main.feed'))
    if media and not media.startswith(('http://', 'https://')):
        flash('Photo link must start with http:// or https://', 'error')
        return redirect(url_for('main.feed'))
    
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # for now nly people can post
        if owner is None or owner['account_type'] != 'person':
            abort(403)
        
        cursor.execute(
            '''
            INSERT INTO post (person_id, text, datetime)
            VALUES (%s, %s, now())
            RETURNING post_id
            ''',
            (owner['owner_id'], text)
        )
        post_id = cursor.fetchone()['post_id']

        if media:
            cursor.execute(
                'INSERT INTO post_media (post_id, media) VALUES (%s, %s)',
                (post_id, media)
            )

        conn.commit()
        flash('Posted!', 'success')
        return redirect(url_for('main.feed'))
    
    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

@bp.route('/<int:post_id>/delete', methods=['POST'])
@login_required
def delete(post_id):
    # imported only here to avoid a cycle
    from .profile import get_owner

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # for now nly people can post
        if owner is None or owner['account_type'] != 'person':
            abort(403)
        
        post = get_own_post(cursor, post_id, owner['owner_id'])

        cursor.execute(
            '''
            DELETE FROM comment_reaction WHERE post_id = %(id)s;
            DELETE FROM post_comment     WHERE post_id = %(id)s;
            DELETE FROM post_reaction    WHERE post_id = %(id)s;
            DELETE FROM post_media       WHERE post_id = %(id)s;
            DELETE FROM post             WHERE post_id = %(id)s;
            ''', 
            {'id': post_id}
        )

        conn.commit()
        flash('Post deleted.', 'success')
        return redirect(request.referrer or url_for('main.feed'))

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

@bp.route('/<int:post_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(post_id):
    # imported only here to avoid a cycle
    from .profile import get_owner

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # for now only people can post
        if owner is None or owner['account_type'] != 'person':
            abort(403)

        post = get_own_post(cursor, post_id, owner['owner_id'])

        if request.method == 'GET':
            # prefill the form with the post's current text and first link
            cursor.execute(
                'SELECT media FROM post_media WHERE post_id = %s ORDER BY media LIMIT 1',
                (post_id,)
            )
            row = cursor.fetchone()
            media = row['media'] if row else ''
            return render_template('post/edit.html', post=post, media=media)

        text = request.form.get('text', '').strip()
        media = request.form.get('media', '').strip()

        if not text:
            flash('Post cannot be empty.', 'error')
            return redirect(url_for('post.edit', post_id=post_id))
        if media and not media.startswith(('http://', 'https://')):
            flash('Photo link must start with http:// or https://', 'error')
            return redirect(url_for('post.edit', post_id=post_id))

        cursor.execute(
            'UPDATE post SET text = %s WHERE post_id = %s',
            (text, post_id)
        )

        # the form has one link box, so replace whatever links the post had
        cursor.execute('DELETE FROM post_media WHERE post_id = %s', (post_id,))
        if media:
            cursor.execute(
                'INSERT INTO post_media (post_id, media) VALUES (%s, %s)',
                (post_id, media)
            )

        conn.commit()
        flash('Post updated.', 'success')
        return redirect(url_for('main.feed'))

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

@bp.route('/<int:post_id>/comment', methods=['POST'])
@login_required
def comment(post_id):
    # imported only here to avoid a cycle
    from .profile import get_owner

    text = request.form.get('text', '').strip()
    back = request.referrer or url_for('main.feed')

    if not text:
        flash('Comment cannot be empty.', 'error')
        return redirect(back)

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # responder_id references person, so only people can comment
        if owner is None or owner['account_type'] != 'person':
            abort(403)

        cursor.execute('SELECT 1 FROM post WHERE post_id = %s', (post_id,))
        if cursor.fetchone() is None:
            abort(404)

        cursor.execute(
            '''
            INSERT INTO post_comment (post_id, responder_id, text, datetime)
            VALUES (%s, %s, %s, now())
            ''',
            (post_id, owner['owner_id'], text)
        )

        conn.commit()
        flash('Comment added.', 'success')
        return redirect(back)

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

@bp.route('/<int:post_id>/comment/<int:comment_id>/delete', methods=['POST'])
@login_required
def delete_comment(post_id, comment_id):
    # imported only here to avoid a cycle
    from .profile import get_owner

    back = request.referrer or url_for('main.feed')

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # responder_id references person, so only people can comment
        if owner is None or owner['account_type'] != 'person':
            abort(403)

        cursor.execute(
            'SELECT responder_id FROM post_comment WHERE comment_id = %s AND post_id = %s',
            (comment_id, post_id)
        )
        row = cursor.fetchone()
        if row is None:
            abort(404)
        if row['responder_id'] != owner['owner_id']:
            abort(403)

        # reactions reference the comment, so they go first
        cursor.execute(
            '''
            DELETE FROM comment_reaction WHERE comment_id = %(cid)s AND post_id = %(pid)s;
            DELETE FROM post_comment     WHERE comment_id = %(cid)s AND post_id = %(pid)s;
            ''',
            {'cid': comment_id, 'pid': post_id}
        )

        conn.commit()
        flash('Comment deleted.', 'success')
        return redirect(back)

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()
    
@bp.route('/<int:post_id>/react', methods=['POST'])
@login_required
def react(post_id):
    # imported only here to avoid a cycle
    from .profile import get_owner

    value = request.form.get('value')
    back = request.referrer or url_for('main.feed')

    if value not in ('like', 'dislike'):
        abort(400)

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:

        owner = get_owner(cursor)

        if owner is None or owner['account_type'] != 'person':
            abort(403)

        cursor.execute('SELECT 1 FROM post WHERE post_id = %s', (post_id,))
        if cursor.fetchone() is None:
            abort(404)
        
        # post_reaction keeps every click, so the newest row is the current reaction
        cursor.execute(
            '''
            SELECT value FROM post_reaction
            WHERE post_id = %s AND reactor_id = %s
            ORDER BY datetime DESC
            LIMIT 1
            ''',
            (post_id, owner['owner_id'])
        )
        current = cursor.fetchone()

        # clicking the reaction you already have takes it back
        # if you have not already reacted, current is None and this if is skipped on the first condition
        if current and current['value'] == value:
            value = 'none'

        cursor.execute(
            '''
            INSERT INTO post_reaction (post_id, reactor_id, value, datetime)
            VALUES (%s, %s, %s, now())
            ''',
            (post_id, owner['owner_id'], value)
        )

        conn.commit()
        return redirect(back)

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()
