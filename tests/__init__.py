"""The tests compare English texts: the app's language setting and the system's are left out."""
from shiftray import i18n

i18n.language = "en"
i18n._table.clear()
