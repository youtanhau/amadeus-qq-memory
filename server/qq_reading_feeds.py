"""Public RSS and Atom inputs for the existing role reading scheduler."""
from html.parser import HTMLParser
from itertools import islice
import re
from urllib.parse import urljoin
from xml.etree import ElementTree

from server.qq_http_reader import fetch_general_page, public_url


FEED_TYPES = ('application/rss+xml', 'application/atom+xml', 'application/rdf+xml',
              'application/xml', 'text/xml', 'text/plain', 'application/octet-stream')


class FeedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.hidden = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style'):
            self.hidden.append(tag)

    def handle_endtag(self, tag):
        if self.hidden and self.hidden[-1] == tag:
            self.hidden.pop()

    def handle_data(self, text):
        if not self.hidden:
            self.parts.append(text)


def item_text(node):
    if node is None:
        return ''
    parser = FeedText()
    parser.feed(' '.join(node.itertext())[:16000])
    return ' '.join(' '.join(parser.parts).split())


def parse_feed(xml, feed_url, topic):
    # Syndication requires neither a DTD nor custom entities. Standard ElementTree
    # does not resolve external resources, and we reject expansion before parsing.
    if re.search(r'<!\s*(?:DOCTYPE|ENTITY)\b', xml, re.I):
        raise ValueError('RSS/Atom 不接受 DTD 或自定义实体')
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as error:
        raise ValueError('RSS/Atom 格式不可读') from error
    kind = root.tag.rsplit('}', 1)[-1]
    paths = {'rss': './{*}channel/{*}item', 'RDF': './{*}item', 'feed': './{*}entry'}
    if kind not in paths:
        raise ValueError('链接没有返回 RSS 或 Atom 订阅源')
    entries = {}
    for item in islice(root.iterfind(paths[kind]), 40):
        title = item_text(item.find('./{*}title'))[:200]
        link = next((node for node in item.iterfind('./{*}link')
                     if node.get('rel', 'alternate') == 'alternate'), None)
        if not title or link is None:
            continue
        try:
            url = public_url(urljoin(feed_url, link.get('href') or (link.text or '').strip()))
        except ValueError:
            continue
        if url == feed_url:
            continue
        summary = next((text for tag in ('description', 'summary', 'encoded', 'content')
                        if (text := item_text(item.find('./{*}'+tag)))), '')
        entries.setdefault(url, {'url':url, 'title':title, 'summary':summary[:3000]})
    words = tuple(dict.fromkeys(topic.casefold().split()))
    return sorted(entries.values(), key=lambda row: sum(word in (row['title']+' '+row['summary']).casefold()
                                                       for word in words), reverse=True)


async def lookup_feed(url, topic):
    xml, final = await fetch_general_page(url, content_types=FEED_TYPES)
    return parse_feed(xml, final, topic)
