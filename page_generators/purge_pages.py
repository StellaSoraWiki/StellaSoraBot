from pywikibot import Page

from utils.wiki_utils import s


def purge_all_pages():
    page_titles = [
        "Banner List",
        "Invite",
        "Characters",
        "List of Discs",
        "Stella_Sora_Wiki",
    ]
    pages = [Page(s, title) for title in page_titles]
    if not s.purgepages(pages):
        raise RuntimeError("Failed to purge one or more pages.")
    for title in page_titles:
        print(f"{title} purged.")


if __name__ == '__main__':
    purge_all_pages()
