from flask import Blueprint, abort, redirect, render_template, request, session, url_for
from psycopg2.extras import RealDictCursor

from .auth import login_required
from .db import get_db

bp = Blueprint('project', __name__)

@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    username = session['username']
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    cursor.execute('''
        SELECT person.fname, person.lname, person.account_id, person.id
        FROM person
        ''')
    all_people = cursor.fetchall()
    cursor.execute('SELECT account.account_id from account WHERE account.username = %s', (username,))
    current_user = cursor.fetchone()['account_id']

    if request.method == 'GET':
        cursor.close()
        return render_template('project/create.html', current_user_id=current_user, all_people=all_people)

    try:
        cursor.execute(
            'INSERT INTO project (title, descr) VALUES (%s, %s) RETURNING proj_id',
            (request.form['title'], request.form['description'])
        )
        proj_id = cursor.fetchone()['proj_id']
        profile_id = session['profile_id']
        cursor.execute('INSERT INTO profile_project (prof_id, proj_id) VALUES (%s, %s)',
            (profile_id, proj_id))

        cursor.execute('SELECT id FROM person WHERE account_id = %s', (current_user,))
        curr_person_id = cursor.fetchone()['id']
        team_lead = request.form['lead_id']
        team = request.form.getlist('team')
        team.append(curr_person_id)
        for p in team:
            is_lead = int(p) == int(team_lead)
            cursor.execute(
                '''
                INSERT INTO project_member (proj_id, member_id, is_lead) VALUES (%s, %s, %s)
                ''',
                (proj_id, p, is_lead)
            )

        # TODO: go through the team members and create profile projects for them
        # which means getting their profile ids
        conn.commit()

    except Exception:
        # print('Exception!')
        conn.rollback()
        raise

    finally:
        cursor.close()

    return redirect(url_for('profile.me'))