"""Standalone browser pages for Plex sign-in and account actions."""

from html import escape

from starlette.responses import HTMLResponse

from musicmind.models.auth import PlexIdentity

AUTH_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

_STYLES = """
:root {
  color-scheme: light;
  --paper: #ede2ce;
  --surface: #fff8e9;
  --ink: #35291e;
  --muted: #655541;
  --hairline: #ccb997;
  --accent: #79502b;
  --accent-hover: #5d3a1d;
}
* { box-sizing: border-box; }
html { background: var(--paper); }
body {
  min-height: 100svh; margin: 0; padding: clamp(1rem, 4vw, 3rem);
  display: grid; place-items: center; color: var(--ink);
  background: radial-gradient(ellipse at 15% 10%, #f8eedc, transparent 70%), var(--paper);
  font: 1rem/1.55 -apple-system, BlinkMacSystemFont, "SF Pro Text", "Segoe UI", sans-serif;
}
.auth {
  width: min(100%, 67rem); min-height: clamp(30rem, 60svh, 39rem);
  display: grid; grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  background: var(--surface); border: 1px solid var(--hairline);
  box-shadow: 0 1.25rem 4rem #593c241a;
}
.auth-copy {
  min-width: 0; display: flex; flex-direction: column; justify-content: center;
  padding: clamp(1.75rem, 5vw, 4rem);
}
.auth-brand {
  margin: 0 0 clamp(2rem, 5vw, 4rem); color: var(--accent);
  font-size: .82rem; font-weight: 800; letter-spacing: .13em;
}
h1 {
  margin: 0; font: 500 clamp(2.6rem, 5vw, 4.65rem)/1.04 "New York", Georgia, serif;
  letter-spacing: -.045em; text-wrap: balance;
}
.auth-description { max-width: 32ch; margin: 1rem 0 1.75rem; color: var(--muted); }
.auth-actions { display: flex; align-items: center; flex-wrap: wrap; gap: .65rem 1.25rem; }
.auth-primary {
  display: inline-flex; align-items: center; justify-content: space-between; gap: 1.5rem;
  min-height: 3rem; padding: .65rem 1rem; border: 1px solid transparent;
  border-radius: .4rem; background: var(--accent); color: #fff;
  font: inherit; font-weight: 700; text-decoration: none; cursor: pointer;
}
.auth-primary:hover { background: var(--accent-hover); }
.profile-picker { display: grid; gap: .9rem; width: 100%; }
.profile-options { display: grid; gap: .25rem; margin: 0; padding: .2rem 0; border: 0; }
.profile-option { display: flex; gap: .7rem; align-items: center; min-height: 2.75rem; cursor: pointer; }
.profile-picker input { accent-color: var(--accent); }
.profile-picker input:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.profile-pin { display: grid; gap: .25rem; width: min(100%, 15rem); }
.profile-pin input { min-height: 2.75rem; width: 100%; border: 1px solid var(--hairline); border-radius: .35rem;
  padding-inline: .65rem; background: var(--surface); color: var(--ink); font: inherit; }
.profile-picker button { justify-self: start; }
.auth-secondary { display: inline-flex; align-items: center; min-height: 2.75rem; color: var(--accent); }
a:focus-visible, button:focus-visible { outline: 3px solid var(--accent); outline-offset: 4px; }
.auth-art {
  min-width: 0; display: grid; place-items: center; overflow: hidden;
  background: radial-gradient(ellipse at 0 0, #6a4938, transparent 70%), #302823;
}
.auth-record {
  position: relative; width: 79%; aspect-ratio: 1; border-radius: 50%;
  background:
    conic-gradient(from 15deg, #0000 8%, #f6c59b20 22%, #0000 35%, #0000 55%, #f6c59b1a 62%, #0000 80%),
    repeating-radial-gradient(circle, #262321 0 .075rem, #34302b .125rem .17rem, #201e1c .2rem .27rem);
  border: 1px solid #827264; box-shadow: 0 1.125rem 2.625rem #0e090690, inset 0 0 0 .45rem #24211f;
}
.auth-record::before {
  content: ""; position: absolute; inset: 33%; border-radius: 50%;
  background: radial-gradient(circle, #35291e 0 4%, #f2dbc0 4.5% 6%, transparent 6.5%),
              repeating-radial-gradient(circle, #0000 0 20%, #66372137 20.5% 21.5%, #0000 22% 32%),
              #c88758;
  box-shadow: 0 0 0 .35rem #171513;
}
@media (max-width: 700px) {
  .auth { grid-template-columns: minmax(0, 1fr); min-height: 0; }
  .auth-art { min-height: 10rem; max-height: 13rem; }
  .auth-record { width: min(72%, 15rem); margin: 1.75rem auto -5rem; }
}
@media (max-height: 520px) and (orientation: landscape) {
  .auth { min-height: 0; }
}
"""


def render_auth_page(*, signed_in=False, role="", message="", status=200, connect_error=False):
    title = "Connect Plex" if connect_error else "Your account" if signed_in else "Sign in"
    description = (f"You’re signed in with Plex as {role}." if signed_in
                   else "Use your Plex account to sign in to MusicMind.")
    if message:
        description = message
    action = (
        ('<a class="auth-secondary" href="/">Back to MusicMind</a>' if role in ("owner", "admin") else "")
        + '<form method="post" action="/auth/logout">'
        '<button class="auth-primary" type="submit">Sign out</button></form>'
        if signed_in else
        '<a class="auth-primary" href="/auth/login">Sign in with Plex <span aria-hidden="true">↗</span></a>'
    )
    if connect_error:
        action = '<a class="auth-primary" href="/settings">Back to Settings</a>'
    return _document(title, description, action, status)


def render_profile_picker(profiles: list[PlexIdentity], state: str):
    options = "".join(
        f'<label class="profile-option"><input type="radio" name="profile_id" '
        f'value="{escape(profile.account_id)}" required><span>{escape(profile.username)}</span></label>'
        for profile in profiles
    )
    action = (
        '<form class="profile-picker" method="post" action="/auth/profile">'
        f'<input type="hidden" name="state" value="{escape(state)}">'
        f'<fieldset class="profile-options"><legend>Profiles</legend>{options}</fieldset>'
        '<label class="profile-pin">Plex PIN, if required'
        '<input type="password" name="pin" inputmode="numeric" maxlength="4" '
        'pattern="[0-9]{4}" autocomplete="off"></label>'
        '<button class="auth-primary" type="submit">Continue</button></form>'
    )
    return _document("Choose a Plex profile", "Select an enabled profile from your Plex Home.", action, 200)


def _document(title, description, action, status):
    return HTMLResponse(f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · MusicMind</title>
<style>{_STYLES}</style>
</head>
<body>
<main class="auth">
  <section class="auth-copy" aria-labelledby="auth-title">
    <p class="auth-brand">MUSICMIND / PLEX</p>
    <h1 id="auth-title">{title}</h1>
    <p class="auth-description">{escape(description)}</p>
    <div class="auth-actions">{action}</div>
  </section>
  <div class="auth-art" aria-hidden="true"><div class="auth-record"></div></div>
</main>
</body>
</html>""", status_code=status, headers={
        **AUTH_HEADERS,
        "Referrer-Policy": "same-origin",
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
                                   "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
    })
