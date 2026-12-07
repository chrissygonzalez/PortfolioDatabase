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
            SELECT p.post_id, p.text, p.datetime,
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

@bp.route('/create', methods=['POST'])
@login_required
def create():
    return redirect(url_for('main.feed'))