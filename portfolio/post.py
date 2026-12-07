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
    return cursor.fetchall()

def get_own_post(cursor, post_id, person_id):
    """Return the post if it exists and belongs to person_id; 404 / 403 otherwise."""
    cursor.execute('SELECT post_id, person_id, text FROM post WHERE post_id = %s', (post_id,))
    post = cursor.fetchone()
    if post is None:
        abort(404)
    if post['person_id'] != person_id:
        abort(403)
    return post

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