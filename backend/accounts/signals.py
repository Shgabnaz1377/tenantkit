from django.dispatch import Signal

# Sent by ``sessions.end_all_sessions`` (password change or reset, "sign out
# everywhere", turning on two-factor), inside its transaction. Receivers revoke
# whatever else lets someone in without signing in. Receivers get: user_id.
all_sessions_ended = Signal()
