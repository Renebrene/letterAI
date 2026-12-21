import sys

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402

with connect() as mb:
    print("Подключение OK, пользователь:", mb.login_result)
    print("\n--- Список папок ---")
    for fi in mb.folder.list():
        try:
            print(fi._asdict())
        except Exception:
            print(repr(fi))
