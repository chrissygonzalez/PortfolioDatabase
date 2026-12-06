from flask import Blueprint, abort, redirect, render_template, request, session, url_for
from psycopg2.extras import RealDictCursor

from .auth import login_required
from .db import get_db

bp = Blueprint('project', __name__)

def _load_people(cursor):
    """All people for the team picker, plus the logged-in person's ids."""
    cursor.execute('SELECT fname, lname, account_id, id FROM person ORDER BY lname, fname')
    all_people = cursor.fetchall()

    cursor.execute('''
        SELECT account.account_id, person.id AS person_id
        FROM account
        JOIN person ON person.account_id = account.account_id
        WHERE account.username = %s
    ''', (session['username'],))
    me = cursor.fetchone()
    if me is None:
        abort(403)   # organizations can't be project members
    return all_people, me


def _save_team(cursor, proj_id, curr_person_id):
    """Insert project_member and profile_project rows from the submitted form."""
    team = {int(x) for x in request.form.getlist('team')}
    team.add(curr_person_id)
    team_lead = int(request.form.get('lead_id', curr_person_id))
    if team_lead not in team:
        team_lead = curr_person_id

    for p in team:
        cursor.execute(
            'INSERT INTO project_member (proj_id, member_id, is_lead) VALUES (%s, %s, %s)',
            (proj_id, p, p == team_lead)
        )

    # link every member's profile to the project (people without a profile are skipped)
    cursor.execute('''
        INSERT INTO profile_project (prof_id, proj_id)
        SELECT prof_id, %s FROM person
        WHERE id = ANY(%s) AND prof_id IS NOT NULL
        ON CONFLICT DO NOTHING
    ''', (proj_id, list(team)))

@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        all_people, me = _load_people(cursor)

        if request.method == 'GET':
            return render_template('project/create.html',
                                   project=None, member_ids=set(), lead_id=None,
                                   current_user_id=me['account_id'], all_people=all_people)

        cursor.execute(
            'INSERT INTO project (title, descr) VALUES (%s, %s) RETURNING proj_id',
            (request.form['title'], request.form['description'])
        )
        proj_id = cursor.fetchone()['proj_id']
        _save_team(cursor, proj_id, me['person_id'])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()

    return redirect(url_for('profile.me'))


@bp.route('/<int:proj_id>/edit', methods=['GET', 'POST'])
@login_required
def edit(proj_id):
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        all_people, me = _load_people(cursor)

        cursor.execute('SELECT proj_id, title, descr FROM project WHERE proj_id = %s', (proj_id,))
        project = cursor.fetchone()
        if project is None:
            abort(404)

        cursor.execute('SELECT member_id, is_lead FROM project_member WHERE proj_id = %s', (proj_id,))
        members = cursor.fetchall()
        member_ids = {m['member_id'] for m in members}
        if me['person_id'] not in member_ids:
            abort(403)   # only team members can edit
        lead_id = next((m['member_id'] for m in members if m['is_lead']), None)

        if request.method == 'GET':
            return render_template('project/create.html',
                                   project=project, member_ids=member_ids, lead_id=lead_id,
                                   current_user_id=me['account_id'], all_people=all_people)

        cursor.execute(
            'UPDATE project SET title = %s, descr = %s WHERE proj_id = %s',
            (request.form['title'], request.form['description'], proj_id)
        )

        # replace the team: clear people's links, keep organizations' links
        cursor.execute('DELETE FROM project_member WHERE proj_id = %s', (proj_id,))
        cursor.execute('''
            DELETE FROM profile_project
            WHERE proj_id = %s
              AND prof_id IN (SELECT prof_id FROM person WHERE prof_id IS NOT NULL)
        ''', (proj_id,))
        _save_team(cursor, proj_id, me['person_id'])

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()

    return redirect(url_for('profile.me'))


@bp.route('/<int:proj_id>/delete', methods=['POST'])
@login_required
def delete(proj_id):
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        # child rows first, because they reference project
        cursor.execute('DELETE FROM project_member  WHERE proj_id = %s', (proj_id,))
        cursor.execute('DELETE FROM profile_project WHERE proj_id = %s', (proj_id,))
        cursor.execute('DELETE FROM project         WHERE proj_id = %s', (proj_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cursor.close()

    return redirect(url_for('profile.me'))