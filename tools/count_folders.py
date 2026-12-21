import sys

sys.path.insert(0, "/home/alexice/projects/letterAI/tools")
from imap_common import connect  # noqa: E402

TARGETS = ["экраны/декабрь", "экраны/январь", "экраны/февраль",
           "экраны/март", "экраны/апрель", "экраны/МАЙ", "экраны/ИЮНЬ",
           "экраны/июль", "экраны/август", "экраны/_октябрь",
           "экраны/_сент", "экраны/ноябрь", "экраны/ы"]

with connect() as mb:
    print(f"{'папка':20} {'писем':>7}  {'самое новое':14}")
    for name in TARGETS:
        try:
            mb.folder.set(name)
            n = len(list(mb.uids()))
            last = "-"
            for msg in mb.fetch("ALL", headers_only=True, mark_seen=False,
                                limit=1, reverse=True):
                last = msg.date_str
            print(f"{name:20} {n:>7}  {str(last):14}")
        except Exception as e:
            print(f"{name:20}  ERROR: {e}")
