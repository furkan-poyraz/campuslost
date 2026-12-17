import os

os.environ["CAMPUSLOST_TESTING"] = "1"

from campuslost.settings import *  # noqa: E402, F401, F403

TESTING = True
DEBUG = False

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}
