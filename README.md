# Portfolio
### List of files
```
portfolio/
├── static/                     css and image files
│   ├── css
│   │   └── style.css
├── templates/                  page layouts
│   └── auth/
│   │   ├── login.html          login form
│   │   └── register.html       register form
│   └── main/
│   │   ├── feed.html           post feed
│   │   ├── home.html           old signed in landing page
│   │   └── index.html          landing page (signed out)
│   └── post/
│   │   ├── _post.html          partial post layout
│   │   └── edit.html           edit post form
│   └── profile/
│   │   ├── all.html            view of all profiles
│   │   ├── create.html         create profile form
│   │   ├── edit.html           edit profile form
│   │   └── view.html           view of one profile
│   └── project/
│   │   ├── create.html         create project form
│   ├── base.html               base template for all pages
├── __init__.py                 creates Flask app
├── auth.py                     handles login, logout, registration
├── db.py                       sets up DB connection
├── main.py                     handles home and feed
├── post.py                     handles post create, delete, view
├── profile.py                  handles profile create, edit, tag, follow
├── project.py                  handles project create, edit, delete
├── create-project-tables.sql   SQL to create all tables
├── seed-profiles.sql           SQL seed data
├── seed.sql                    SQL seed data
```

### Team contributions
We all worked on the whole app, but we each led work on specific features:
- Chrissy: projects, landing page, CSS, blueprints
- Mitzi: profiles, posts, feed, comments
- Nomunaa: auth, tags, search, seed data

### SQL queries and use cases
Queries and use cases are described in [USE_CASES.md](USE_CASES.md)