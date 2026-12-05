from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from .auth import login_required
from .db import get_db

bp = Blueprint('profile', __name__)

# constants, to make the contact field grabbing easiers

# Contact info lives in separate tables for people and organizations.
# Table and column names are fixed here and never come from the request,
# so it's safe to put them into SQL strings; values still go through %s.
CONTACT_TABLES = {
    'person': {'email': 'person_email', 'phone': 'person_phone', 'address': 'person_address'},
    'organization': {'email': 'org_email', 'phone': 'org_phone', 'address': 'org_address'},
}
OWNER_COLUMNS = {'person': 'person_id', 'organization': 'org_id'}

# Columns for each kind of contact info, with max lengths from create-project-tables.sql
CONTACT_FIELDS = {
    'email': {'email': 50},
    'phone': {'phone': 15},
    'address': {
        'street_num': 10, 'street_name': 20, 'city': 20,
        'state': 2, 'country': 20, 'postal': 10,
    },
}

# state is the only address column not in the primary key, so it's the only
# optional one, and it isn't used to find which row to change
OPTIONAL_FIELDS = {'state'}

def get_owner(cursor):
    """Look up the logged-in account's type, owner id, and profile id."""
    cursor.execute(
        '''
        SELECT
            person.id AS person_id,
            person.prof_id AS person_prof_id,
            organization.org_id,
            organization.prof_id AS org_prof_id
        FROM account
        LEFT JOIN person
            ON person.account_id = account.account_id
        LEFT JOIN organization
            ON organization.account_id = account.account_id
        WHERE account.username = %s
        ''',
        (session['username'],)
    )
    account = cursor.fetchone()

    if account is None:
        return None

    if account['person_id'] is not None:
        return {
            'account_type': 'person',
            'owner_id': account['person_id'],
            'prof_id': account['person_prof_id'],
        }

    return {
        'account_type': 'organization',
        'owner_id': account['org_id'],
        'prof_id': account['org_prof_id'],
    }

def get_contacts(cursor, owner):
    """Get the acct owner's emails, phones, and addresses"""
    table_names = CONTACT_TABLES[owner['account_type']]
    owner_col = OWNER_COLUMNS[owner['account_type']]
    contacts = {}
    for kind, columns in CONTACT_FIELDS.items():
        column_list = ', '.join(columns)
        cursor.execute(
            f'SELECT {column_list} FROM {table_names[kind]} '
            f'WHERE {owner_col} = %s ORDER BY {column_list}',
            (owner['owner_id'],)
        )
        contacts[kind] = cursor.fetchall()
    return contacts

def get_profile_tags(cursor, prof_id):
    """Get all tags associated with a profile."""
    cursor.execute(
        '''
        SELECT tag.tag_id, tag.content
        FROM profile_tag
        JOIN tag ON tag.tag_id = profile_tag.tag_id
        WHERE profile_tag.prof_id = %s
        ORDER BY tag.content
        ''',
        (prof_id,)
    )
    return cursor.fetchall()

def read_contact_form(kind, prefix=''):
    """iterate through one entry from the submitted form.
    Returns (values, error). prefix='old_' reads the hidden original values.
    """
    values = {}
    for column, max_length in CONTACT_FIELDS[kind].items():
        value = request.form.get(prefix + column, '').strip()
        if not value and column not in OPTIONAL_FIELDS:
            return None, 'All fields are required (except state)'
        if len(value) > max_length:
            label = column.replace('_', ' ').capitalize()
            return None, f'{label} must be {max_length} characters or less'
        values[column] = value or None
    return values, None

@bp.route('/create', methods=['GET', 'POST'])
@login_required
def create():
    username = session['username']
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        # Find out whether this account belongs to a person or organization
        cursor.execute(
            '''
            SELECT
                person.id AS person_id,
                person.prof_id AS person_prof_id,
                organization.org_id,
                organization.prof_id AS org_prof_id
            FROM account
            LEFT JOIN person
                ON person.account_id = account.account_id
            LEFT JOIN organization
                ON organization.account_id = account.account_id
            WHERE account.username = %s
            ''',
            (username,)
        )
        account = cursor.fetchone()

        if account is None:
            return redirect(url_for('auth.login'))

        # Identify the account type and check for an existing profile
        if account['person_id'] is not None:
            account_type = 'person'
            existing_prof_id = account['person_prof_id']
            owner_id = account['person_id']
        else:
            account_type = 'organization'
            existing_prof_id = account['org_prof_id']
            owner_id = account['org_id']

        # Don't create a second profile
        if existing_prof_id is not None:
            return redirect(url_for('main.home'))

        if request.method == 'POST':
            tagline = request.form.get('tagline', '').strip()

            if len(tagline) > 100:
                return render_template(
                    'profile/create.html',
                    error='Tagline must be 100 characters or fewer'
                )

            # Create the profile and get its generated ID
            cursor.execute(
                'INSERT INTO profile (tagline) VALUES (%s) RETURNING prof_id',
                (tagline,)
            )
            prof_id = cursor.fetchone()['prof_id']

            # Connect the new profile to its owner
            if account_type == 'person':
                cursor.execute(
                    'UPDATE person SET prof_id = %s WHERE id = %s',
                    (prof_id, owner_id)
                )
            else:
                cursor.execute(
                    'UPDATE organization SET prof_id = %s WHERE org_id = %s',
                    (prof_id, owner_id)
                )

            conn.commit()
            return redirect(url_for('main.home'))

        return render_template('profile/create.html')

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()


# user's own profile
@bp.route('/me', methods=['GET'])
@login_required
def me():
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        owner = get_owner(cursor)
    finally:
        cursor.close()

    if owner is None:
        return redirect(url_for('auth.login'))

    if owner['prof_id'] is None:
        return redirect(url_for('main.home'))

    session['profile_id'] = owner['prof_id']
    return redirect(url_for('profile.view', prof_id=owner['prof_id']))


# others' profile
@bp.route('/<int:prof_id>', methods=['GET'])
@login_required
def view(prof_id):
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)
        is_my_profile = owner is not None and owner['prof_id'] == prof_id

        # header
        cursor.execute(
            '''
            SELECT profile.prof_id, profile.tagline,
            CASE WHEN person.id is not null then 'person'
                 ELSE 'organization' end as prof_type,
            COALESCE(person.fname || ' ' || person.lname, organization.title) as name,
            person.id as person_id,
            organization.org_id
            FROM profile
            LEFT JOIN person on person.prof_id = profile.prof_id
            LEFT JOIN organization on organization.prof_id = profile.prof_id
            WHERE profile.prof_id = %s
            ''', 
            (prof_id,)
        )

        profile = cursor.fetchone()
        if profile is None:
            abort(404)

        # follower count and following status
        if profile['prof_type'] == 'person':
            cursor.execute(
                '''
                SELECT COUNT(*) AS follower_count
                FROM following
                WHERE follows_person_id = %s
                ''',
                (profile['person_id'],)
            )
            follower_count = cursor.fetchone()['follower_count']

            is_following = False
            if owner is not None and owner['account_type'] == 'person':
                cursor.execute(
                    '''
                    SELECT EXISTS (
                        SELECT 1
                        FROM following
                        WHERE person_id = %s
                        AND follows_person_id = %s
                    ) AS is_following
                    ''',
                    (owner['owner_id'], profile['person_id'])
                )
                is_following = cursor.fetchone()['is_following']

        else:
            cursor.execute(
                '''
                SELECT COUNT(*) AS follower_count
                FROM following_org
                WHERE follows_org_id = %s
                ''',
                (profile['org_id'],)
            )
            follower_count = cursor.fetchone()['follower_count']

            is_following = False
            if owner is not None and owner['account_type'] == 'person':
                cursor.execute(
                    '''
                    SELECT EXISTS (
                        SELECT 1
                        FROM following_org
                        WHERE person_id = %s
                        AND follows_org_id = %s
                    ) AS is_following
                    ''',
                    (owner['owner_id'], profile['org_id'])
                )
                is_following = cursor.fetchone()['is_following']

        can_follow = (
            owner is not None
            and owner['account_type'] == 'person'
            and not is_my_profile
        )

        # tags
        cursor.execute(
            '''
            SELECT tag.tag_id, tag.content
            FROM profile_tag
            JOIN tag on tag.tag_id = profile_tag.tag_id
            WHERE profile_tag.prof_id = %s
            ORDER BY tag.content
            ''', 
            (prof_id,)
        )
        tags = cursor.fetchall()

        # contact info
        cursor.execute(
            '''
            -- emails
            SELECT person_email.email as contact, 'email' as contact_type
            FROM person
            JOIN person_email ON person_email.person_id = person.id
            WHERE person.prof_id = %s
            UNION ALL
            SELECT org_email.email as contact, 'email' as contact_type
            FROM organization
            JOIN org_email ON org_email.org_id = organization.org_id
            WHERE organization.prof_id = %s

            UNION ALL
            
            -- phones
            SELECT person_phone.phone as contact, 'phone' as contact_type
            FROM person
            JOIN person_phone ON person_phone.person_id = person.id
            WHERE person.prof_id = %s
            UNION ALL
            SELECT org_phone.phone as contact, 'phone' as contact_type
            FROM organization
            JOIN org_phone ON org_phone.org_id = organization.org_id
            WHERE organization.prof_id = %s
            ORDER BY contact_type, contact
            ''', 
            (prof_id, prof_id, prof_id, prof_id,)
        )
        contacts = cursor.fetchall()

        # addresses
        cursor.execute(
            '''
            SELECT a.street_num, a.street_name, a.city, a.country, a.postal
            FROM person
            JOIN person_address a on a.person_id = person.id
            WHERE person.prof_id = %s
            UNION ALL
            SELECT a.street_num, a.street_name, a.city, a.country, a.postal
            FROM organization
            JOIN org_address a on a.org_id = organization.org_id
            WHERE organization.prof_id = %s
            ORDER BY country, city, street_name, street_num
            ''', 
            (prof_id, prof_id)
        )
        addresses = cursor.fetchall()

        #projects
        cursor.execute(
            '''
            SELECT project.proj_id, project.title, project.descr,
                   coalesce(
                       json_agg(
                           json_build_object(
                               'id', person.id,
                               'fname', person.fname,
                               'lname', person.lname,
                               'is_lead', project_member.is_lead
                           )
                           ORDER BY project_member.is_lead DESC, person.lname
                       ) FILTER (WHERE person.id IS NOT NULL),
                       '[]'::json
                   ) AS members
            FROM profile_project
            JOIN project ON project.proj_id = profile_project.proj_id
            LEFT JOIN project_member ON project_member.proj_id = project.proj_id
            LEFT JOIN person ON person.id = project_member.member_id
            WHERE profile_project.prof_id = %s
            GROUP BY project.proj_id
            ORDER BY project.title
            ''', 
            (prof_id,)
        )
        projects = cursor.fetchall()

        # membership / or member of 
        
        cursor.execute(
            '''
            -- Organizations a person belongs to
            SELECT organization.title AS name, organization.prof_id,
                string_agg(membership.role, ', ' ORDER BY membership.role) AS roles
            FROM person
            JOIN membership ON membership.person_id = person.id
            JOIN organization ON organization.org_id = membership.org_id
            WHERE person.prof_id = %s
            GROUP BY organization.org_id, organization.title, organization.prof_id

            UNION ALL

            -- Organizations a person follows
            SELECT organization.title AS name, organization.prof_id,
                'Follower' AS roles
            FROM person
            JOIN following_org ON following_org.person_id = person.id
            JOIN organization ON organization.org_id = following_org.follows_org_id
            WHERE person.prof_id = %s

            UNION ALL

            -- People who formally belong to an organization
            SELECT person.fname || ' ' || person.lname AS name, person.prof_id,
                string_agg(membership.role, ', ' ORDER BY membership.role) AS roles
            FROM organization
            JOIN membership ON membership.org_id = organization.org_id
            JOIN person ON person.id = membership.person_id
            WHERE organization.prof_id = %s
            GROUP BY person.id, person.fname, person.lname, person.prof_id

            UNION ALL

            -- People who follow an organization
            SELECT person.fname || ' ' || person.lname AS name, person.prof_id,
                'Follower' AS roles
            FROM organization
            JOIN following_org ON following_org.follows_org_id = organization.org_id
            JOIN person ON person.id = following_org.person_id
            WHERE organization.prof_id = %s

            ORDER BY name
            ''',
            (prof_id, prof_id, prof_id, prof_id)
        )
        membership = cursor.fetchall()

        # to decide on following later

        return render_template(
            'profile/view.html',
            is_my_profile=is_my_profile,
            profile=profile,
            tags=tags,
            contacts=contacts,
            addresses=addresses,
            projects=projects,
            membership=membership,
            follower_count=follower_count,
            is_following=is_following,
            can_follow=can_follow
        )
    
    finally:
        cursor.close()

# Follow / unfollow a profile
@bp.route('/follow/<int:prof_id>', methods=['POST'])
@login_required
def follow(prof_id):
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        # Only person accounts can follow
        if owner is None or owner['account_type'] != 'person':
            abort(403)

        # Find the profile being followed
        cursor.execute(
            '''
            SELECT person.id AS person_id,
                   organization.org_id,
                   CASE WHEN person.id IS NOT NULL
                        THEN 'person'
                        ELSE 'organization'
                   END AS prof_type
            FROM profile
            LEFT JOIN person ON person.prof_id = profile.prof_id
            LEFT JOIN organization ON organization.prof_id = profile.prof_id
            WHERE profile.prof_id = %s
            ''',
            (prof_id,)
        )
        target = cursor.fetchone()

        if target is None:
            abort(404)

        # Prevent following yourself
        if owner['prof_id'] == prof_id:
            abort(400)

        # Select the appropriate following table
        if target['prof_type'] == 'person':
            table = 'following'
            target_column = 'follows_person_id'
            target_id = target['person_id']
        else:
            table = 'following_org'
            target_column = 'follows_org_id'
            target_id = target['org_id']

        # Check whether the user already follows this profile
        cursor.execute(
            f'''
            SELECT EXISTS (
                SELECT 1 FROM {table}
                WHERE person_id = %s
                AND {target_column} = %s
            ) AS is_following
            ''',
            (owner['owner_id'], target_id)
        )

        is_following = cursor.fetchone()['is_following']

        if is_following:
            # Unfollow
            cursor.execute(
                f'''
                DELETE FROM {table}
                WHERE person_id = %s
                AND {target_column} = %s
                ''',
                (owner['owner_id'], target_id)
            )
        else:
            # Follow
            cursor.execute(
                f'''
                INSERT INTO {table} (person_id, {target_column})
                VALUES (%s, %s)
                ON CONFLICT DO NOTHING
                ''',
                (owner['owner_id'], target_id)
            )

        conn.commit()

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

    return redirect(url_for('profile.view', prof_id=prof_id))

# all profiles
@bp.route('/profiles', methods=['GET'])
@login_required
def all_profiles():
    # username = session['username']
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        cursor.execute('''
            SELECT person.fname, person.lname, person_address.city, person_address.state, profile.tagline, profile.prof_id 
            FROM person
            LEFT JOIN person_address
                ON person.id = person_address.person_id
            LEFT JOIN profile
                ON profile.prof_id = person.prof_id
            WHERE profile.prof_id IS NOT NULL;
         ''')
        people_with_profiles = cursor.fetchall()
        #print(people_with_profiles)

        cursor.execute('''
            SELECT organization.title, org_address.city, org_address.state, profile.tagline, profile.prof_id 
            FROM organization
            LEFT JOIN org_address
                ON organization.org_id = org_address.org_id
            LEFT JOIN profile
                ON profile.prof_id = organization.prof_id
            WHERE profile.prof_id IS NOT NULL;''')
        orgs_with_profiles = cursor.fetchall()
        #print(orgs_with_profiles)

        return render_template('profile/all.html', people=people_with_profiles, orgs=orgs_with_profiles)

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

# edit your profile
@bp.route('/edit', methods=['GET', 'POST'])
@login_required
def edit():
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        owner = get_owner(cursor)

        # login first
        if owner is None:
            return redirect(url_for('auth.login'))
        
        # make a profile first
        if owner['prof_id'] is None:
            return redirect(url_for('profile.create'))
        
        if request.method == 'POST':
            form = {
                'tagline': request.form.get('tagline', '').strip(),
                'fname': request.form.get('fname', '').strip(),
                'lname': request.form.get('lname', '').strip(),
                'title': request.form.get('title', '').strip(),
            }
            error = None
            if len(form['tagline']) > 100:
                error = 'Tagline must be 100 characters or less'

            elif owner['account_type'] == 'person':
                if not form['fname'] or not form['lname']:
                    error = 'First and last name are required'
                elif len(form['fname']) > 20 or len(form['lname']) > 20:
                    error = 'First and last name must be 20 characters or less'
            else:
                if not form['title']:
                    error = 'Title is required'
                elif len(form['title']) > 20:
                    error = 'Title must be 20 characters or less '
            
            if error:
                # what was there before
                return render_template(
                    'profile/edit.html',
                    account_type=owner['account_type'],
                    profile=form,
                    contacts=get_contacts(cursor, owner),
                    tags=get_profile_tags(cursor, owner['prof_id']),
                    error=error
                )
            
            cursor.execute(
                'UPDATE profile SET tagline = %s WHERE prof_id = %s',
                (form['tagline'], owner['prof_id'])
            )

            if owner['account_type'] == 'person':
                cursor.execute(
                    'UPDATE person SET fname = %s, lname = %s WHERE id = %s',
                    (form['fname'], form['lname'], owner['owner_id'])
                )
            else: # if organization
                cursor.execute(
                    'UPDATE organization SET title = %s WHERE org_id = %s',
                    (form['title'], owner['owner_id'])
                )

            conn.commit()
            flash('Profile saved', 'success')
            return redirect(url_for('profile.edit'))
        
        # GET - get all the current stuff that was just updated
        cursor.execute(
            '''
            SELECT profile.tagline, person.fname, person.lname, organization.title
            FROM profile
            LEFT JOIN person ON person.prof_id = profile.prof_id
            LEFT JOIN organization ON organization.prof_id = profile.prof_id
            WHERE profile.prof_id = %s
            ''',
            (owner['prof_id'],)
        )
        profile = cursor.fetchone()

        return render_template(
            'profile/edit.html',
            account_type=owner['account_type'],
            profile=profile,
            contacts=get_contacts(cursor, owner),
            tags=get_profile_tags(cursor, owner['prof_id'])
        )
    
    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

# separate route for adding contacts with POST method
@bp.route('/contact/<kind>/<action>', methods=['POST'])
@login_required
def contact(kind, action):
    if kind not in CONTACT_FIELDS or action not in ('add', 'update', 'delete'):
        abort(404)

    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)
    try:
        owner = get_owner(cursor)
        if owner is None:
            return redirect(url_for('auth.login'))
        
        if owner['prof_id'] is None: 
            return redirect(url_for('profile.create'))

        table = CONTACT_TABLES[owner['account_type']][kind]
        owner_col = OWNER_COLUMNS[owner['account_type']]

        # if update or delete we need to find the row in the table
        if action in ('update', 'delete'):
            old, error = read_contact_form(kind, prefix='old_')
            # old is a dict of k, v pair that exists for each value of the contact
            if error:
                abort(400)
            key_columns = [c for c in old if c not in OPTIONAL_FIELDS]
            # where turns old^ into an AND statement
            where = ' AND '.join([f'{owner_col} = %s'] + [f'{c} = %s' for c in key_columns])
            where_params = [owner['owner_id']] + [old[c] for c in key_columns]
        
        # if add or update we need to read the new values
        if action in ('add', 'update'):
            new, error = read_contact_form(kind)
            if error:
                flash(error, 'error')
                return redirect(url_for('profile.edit'))
        
        # if add...
        if action == 'add':
            columns = [owner_col] + list(new)
            placeholders = ', '.join(['%s'] * len(columns))
            cursor.execute(
                # these f strings cannot be hacked because 
                # table and column names come from our constants, not user input
                # the user input -
                # only one insertion comes from user input, which is values
                # and values is inserted using %s format, like is the default safe way
                f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({placeholders})',
                [owner['owner_id']] + list(new.values())
            )
        
        # if update...
        elif action == 'update':
            assignments = ', '.join(f'{c} = %s' for c in new)
            cursor.execute(
                f'UPDATE {table} SET {assignments} WHERE {where}',
                list(new.values()) + where_params
            )
        
        # if delete...
        else:
            cursor.execute(f'DELETE FROM {table} WHERE {where}', where_params)

        conn.commit()

    except errors.UniqueViolation:
        conn.rollback()
        flash(f'You already have that {kind}', 'error')

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

    return redirect(url_for('profile.edit'))

# Add a tag to your own profile
@bp.route('/tag/add', methods=['POST'])
@login_required
def add_tag():
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        if owner is None:
            return redirect(url_for('auth.login'))

        if owner['prof_id'] is None:
            return redirect(url_for('profile.create'))

        content = request.form.get('content', '').strip()

        if not content:
            flash('Tag cannot be empty', 'error')
            return redirect(url_for('profile.edit'))

        if len(content) > 255:
            flash('Tag must be 255 characters or fewer', 'error')
            return redirect(url_for('profile.edit'))

        # Check whether this tag already exists
        cursor.execute(
            'SELECT tag_id FROM tag WHERE LOWER(content) = LOWER(%s)',
            (content,)
        )
        tag = cursor.fetchone()

        # Create the tag if it doesn't exist
        if tag is None:
            cursor.execute(
                'INSERT INTO tag (content) VALUES (%s) RETURNING tag_id',
                (content,)
            )
            tag = cursor.fetchone()

        # Associate the tag with the user's profile
        cursor.execute(
            '''
            INSERT INTO profile_tag (prof_id, tag_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            ''',
            (owner['prof_id'], tag['tag_id'])
        )

        conn.commit()
        flash('Tag added', 'success')

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

    return redirect(url_for('profile.edit'))

# Remove a tag from your own profile
@bp.route('/tag/remove/<int:tag_id>', methods=['POST'])
@login_required
def remove_tag(tag_id):
    conn = get_db()
    cursor = conn.cursor(cursor_factory=RealDictCursor)

    try:
        owner = get_owner(cursor)

        if owner is None:
            return redirect(url_for('auth.login'))

        if owner['prof_id'] is None:
            return redirect(url_for('profile.create'))

        cursor.execute(
            '''
            DELETE FROM profile_tag
            WHERE prof_id = %s AND tag_id = %s
            ''',
            (owner['prof_id'], tag_id)
        )

        conn.commit()
        flash('Tag removed', 'success')

    except Exception:
        conn.rollback()
        raise

    finally:
        cursor.close()

    return redirect(url_for('profile.edit'))