from flask import Blueprint, redirect, render_template, session, url_for
from psycopg2.extras import RealDictCursor

from .auth import login_required
from .db import get_db
from .profile import get_owner
from .post import get_posts

bp = Blueprint('main', __name__)


@bp.route('/')
def index():
    return render_template('main/index.html')


@bp.route('/home')
@login_required
def home():
    username = session['username']

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute(
        '''
        SELECT account.account_id, person.id AS person_id, organization.org_id
        FROM account
        LEFT JOIN person ON person.account_id = account.account_id
        LEFT JOIN organization ON organization.account_id = account.account_id
        WHERE account.username = %s
        ''',
        (username,)
    )
    row = cursor.fetchone()

    if row is None:
        # Session refers to an account that no longer exists
        cursor.close()
        session.pop('username', None)
        return redirect(url_for('auth.login'))

    if row['person_id'] is not None:
        account_type = 'person'
        session['account_type'] = 'person'
        cursor.execute('SELECT * FROM person WHERE id = %s', (row['person_id'],))
    else:
        account_type = 'organization'
        session['account_type'] = 'organization'
        cursor.execute('SELECT * FROM organization WHERE org_id = %s', (row['org_id'],))
    data = cursor.fetchone()

    if data['prof_id'] is not None:
        session['profile_id'] = data['prof_id']
        return redirect(url_for('profile.me'))

    cursor.close()

    return render_template('main/home.html', username=username, account_type=account_type, data=data)

@bp.route('/feed')
@login_required
def feed():

    try:
        conn = get_db()
        cursor = conn.cursor(cursor_factory=RealDictCursor)
        owner = get_owner(cursor)

        # orgs can't post or follow, so they have no feed
        if owner is None or owner['account_type'] != 'person':
            posts, can_post, my_person_id = [], False, None
        else:
            can_post = True
            my_person_id = owner['owner_id']
            cursor.execute("SELECT follows_person_id FROM following WHERE person_id = %s", (my_person_id,))
            person_ids = [my_person_id] + [row['follows_person_id'] for row in cursor.fetchall()]
            posts = get_posts(cursor, person_ids)
        
        cursor.execute("SELECT follows_person_id FROM following WHERE person_id = %s", (owner['owner_id'],))
        person_ids = [owner['owner_id']] + [row['follows_person_id'] for row in cursor.fetchall()]
        posts = get_posts(cursor, person_ids)

    finally:
        cursor.close()
    
    return render_template(
        'main/feed.html', 
        posts=posts, 
        can_post=can_post, 
        my_person_id=my_person_id)

