# ephios-content

Standalone **News, Procedures, and Document Pages** plugin for stock [ephios](https://ephios.de/) (`>= 0.27`).

## Features

- **News articles** with "Important news" pinning (surfaced on the ephios home page via `HTML_HOMEPAGE_INFO`) and dedicated list/detail views.
- **Procedures** and **Document pages** with numeric IDs, categories (with inline category management), reusable templates, search & category filtering, and per-page visibility/responsibility permissions (groups and individuals via `django-guardian`).
- **Built-in rich-text HTML editor** with strict server-side HTML sanitization (`bleach`), zero external JS/CDN dependencies, and full compatibility with stock ephios CSP (`script-src 'self'`).
- **Self-contained media & file attachments**:
  - Cover pictures and inline editor images automatically validated, resized (max 1200 px), and converted to WebP via `Pillow`.
  - Per-page downloadable file attachments with permission-checked serving and automatic storage cleanup on detach/delete.
  - Periodic pruning of abandoned draft image uploads.
- **Stock ephios integration**:
  - Auto-discovered via `[project.entry-points."ephios.plugins"]` (no `INSTALLED_APPS` or URL edits required).
  - Navbar links for News, Procedures, and Documents via `nav_link`.
  - Group permission checkboxes on the stock ephios group form via `register_group_permission_fields`.
  - Audit logging via `ephios.modellogging` with redacted body changes (records *that* text changed without storing full HTML bodies in logs).

## Installation

```bash
pip install ephios-content
python -m ephios migrate
```

Then enable **News and Procedures** in ephios under **Management → Settings → Plugins**, and grant group permissions under **Management → Groups**.

## Compatibility

- Tested against pure, unmodified stock `ephios==0.27.1` on both SQLite and PostgreSQL.
- Zero extra third-party runtime dependencies beyond `ephios>=0.27` (uses `bleach`, `Pillow`, `django-filter`, `django-guardian`, `django-select2`, and `djangoformsetjs` already shipped with ephios).

## Development & Testing

```bash
pip install -e . pytest pytest-django
pytest
```

## License

MIT — see [LICENSE](LICENSE).
