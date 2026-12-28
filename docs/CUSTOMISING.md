# Customising Vitalis

Two settings pages sit next to the General settings page: **Appearance** (`/settings/appearance`) and
**Notifications** (`/settings/notifications`). Both are plain forms. Every control works without JavaScript, and the
settings are stored in your logbook (the `settings` table), not in the browser. Nothing on these pages changes what
a safety rule shows or blocks.

## Appearance

| Setting | Choices | Notes |
|---|---|---|
| Theme | Match my system (default), Light, Dark, High contrast | Body text meets WCAG AA (4.5:1) in every theme; High contrast meets 7:1. Health status lines and safety cards stay at full strength in High contrast; boxes get a visible 2 px edge and links are underlined. |
| Accent colour | Blue (default), Teal, Green, Purple, Rose, Brown, or Custom `#rrggbb` | A custom colour that is too light to read on a light page is refused with a plain message. Dark themes lighten the accent automatically so links and buttons stay readable. High contrast always uses its own yellow accent. |
| Density | Comfortable (default), Compact | Spacing only. |
| Text size | Small, Medium (default), Large | The page is sized in `rem`, so browser zoom still works on top. |
| Motion | Follow my system (default), Reduce motion | The system "reduce motion" setting is always honoured. |
| Keyboard shortcuts | Off by default | When on, a small script (`/static/shortcuts.js`) loads. Press `g` then `t` Today, `l` Log, `p` Plans, `r` Reminders, `s` Settings, `a` Appearance, `n` Notifications. Ignored while typing in a field. |
| Today cards | Show or hide and move up or down: Daily actions, Log today, Next reminders, Quiet hours and nudges | Plain buttons, no drag and drop. If a safety rule has switched plans off (for example a minor signal), the daily card that explains why is shown even when hidden. |
| Reset | Button | Restores every default above, including card order. |

How it is applied: the server writes `data-theme`, `data-density`, `data-text` and `data-motion` on the `<html>` tag and
serves the per-person colour variables from `/theme.css` (same origin, `ETag`, `Cache-Control: no-cache`). There is no
inline style or script, so the strict Content-Security-Policy is unchanged. Design tokens are CSS variables
(`--bg`, `--fg`, `--muted`, `--line`, `--card`, `--accent`, `--accent-fg`, `--focus`, `--gap`, `--pad`).

## Notifications

Vitalis can show a small desktop notification on Ubuntu (GNOME) through the freedesktop notification service, with
`notify-send` as the fallback. If neither works the app carries on and the page says why.

Only neutral nudges that you switch on yourself exist. Each is a fixed sentence such as "Want to log last night's
sleep? Only if it suits you." There are no medication, dose or treatment reminders among them, no advice, and no
health claims (`tests/daemon/test_notification_copy_neutral.py` checks the wording against a deny-list). Reminders you
write yourself on the Reminders page are a separate feature and are unchanged.

| Setting | Default | Notes |
|---|---|---|
| Master switch (optional nudges allowed) | On | Does not turn any kind on by itself. Reminders you wrote are not affected. |
| Prompt to log last night's sleep | Off, 09:30 | Skipped if sleep is already logged today. |
| Prompt to log any movement | Off, 18:00 | Skipped if movement is already logged today. |
| Prompt to note what you ate | Off, 13:00 | Skipped if a meal is already logged today. |
| Habit check-in | Off, 20:00 | Only when you have an active habit with no check-in today. |
| Weekly review | Off, Sundays 17:00 | Once per week. |
| Prompt to write a note today | Off, 19:00 | Existing nudge. |
| Daily actions ready, weekly summary ready | Off | Existing nudges. |
| Quiet hours | 21:30 to 08:00 | The same setting as on the General page. Nudges wait. |
| Most nudges per day | 3 | Can be lowered, never raised above 3. |
| Least time between two nudges | No minimum | 0, 15, 30, 60 or 120 minutes. |
| Snooze | None | 15 minutes or 1 hour; "Clear snooze" ends it. |
| Show a reminder's own label | Off | Otherwise the lock screen says "You have a reminder". |

Safety holds. The food, movement and habit prompts stay quiet while the eating-disorder caution is on, while the profile
says pregnant, trying, planning, postpartum or breastfeeding, and on a day with a symptom entry. Every new prompt stays
quiet on a possible-minor signal. A crisis capture silences all nudges for 72 hours (existing rule). Each nudge is
sent at most once per period and survives a restart (claim, then send).

The page also has a **Send a test notification** button (a fixed sentence, not counted as a nudge), a status line
("Desktop notifications: working / not tested yet / not available: reason"), and an inbox of the last 20 notifications.

### The background helper

Nudges are sent by the reminder daemon, so it has to run. Install it as a systemd *user* service (no root):

```
vitalis notify install --dry-run   # prints the unit file and the commands; changes nothing
vitalis notify install             # writes ~/.config/systemd/user/vitalis-daemon.service, enable --now
vitalis notify status              # installed? enabled? active? desktop possible?
vitalis notify uninstall           # disable --now, delete the unit; your data is kept
```

The commands are explicit, print every step, and are safe to repeat. The unit runs at low priority with a small CPU
share, may only write the Vitalis data directory, and cannot use the network. The reference unit also lives in `packaging/vitalis-daemon.service`.
