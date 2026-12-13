# Make a site!

import copy
import dataclasses
import datetime
import logging
import os
import os.path
import re
import time

import bleach
import bleach.css_sanitizer
from django.conf import settings
from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.http import HttpResponse, Http404, JsonResponse
from django.shortcuts import render, get_object_or_404, redirect
from django.template import RequestContext, Template
from django.views.decorators.cache import patch_cache_control
from django.views.static import serve as serve_static
from django_sendfile import sendfile

from djstell.pages.models import Entry, Article, Tag

logger = logging.getLogger(__name__)

## Blog stuff

def add_entries(c, ents):
    ents = list(ents)
    c['entries'] = ents
    if ents:
        c['min_date'] = min(e.when for e in ents)
        c['max_date'] = max(e.when for e in ents)

def abs_url(url):
    if not url:
        return url
    absurl = settings.EXT_BASE
    if not absurl.endswith('/') and not url.startswith('/'):
        absurl += '/'
    absurl += url
    return absurl

def render_or_redirect(request, template, c, obj):
    """For views which might post comments: render or redirect."""
    # Kind of a gross hack: processing the post is done deep in the
    # honey templatetag.  We put a mutable list in the context so
    # that the templatetag can send data back about whether to redirect
    # (if the post was finished) or not (if the post was not).
    c['should_redirect'] = [False]
    resp = render(request, template, c)
    if c['should_redirect'][0]:
        resp = redirect(obj.permaurl())
    else:
        # There's only one logged-in user, so we can just switch the cache based
        # on is_anonymous or not.
        patch_cache_control(resp, public=request.user.is_anonymous)
    return resp

def entry(request, year, month, slug):
    """ Single entry.
    """
    ent = get_object_or_404(Entry.all_entries.prefetch_related('tags', 'via_set__link'), when__year=int(year), when__month=int(month), slug=slug)
    c = {}

    url = abs_url(ent.permaurl())

    blogld = copy.copy(JSONLD["BlogPosting"])
    blogld["@id"] = f"{url}#blogposting"
    blogld["datePublished"] = ent.when.isoformat()
    blogld["headline"] = ent.title
    blogld["url"] = url

    c["jsonld_objs"] = [
        blogld,
        JSONLD["Person"],
    ]

    c['entry'] = ent
    c['title'] = ent.title
    c['url'] = url
    c['features'] = ent.features.split(';')
    c['bodyclass'] = 'blog oneentry'
    c['min_date'] = c['max_date'] = ent.when
    c['description'] = ent.ogdescription()
    c['image'] = abs_url(ent.image)
    c['image_alt'] = ent.image_alt
    if ent.draft:
        c['comments'] = None
    else:
        c['comments'] = {
            'entryid': ent.entryid(),
            'url': abs_url(ent.permaurl()),
            'title': ent.title,
            'closed': ent.comments_closed,
            }
    return render_or_redirect(request, 'oneentry.html', c, ent)

def entry_by_date(request, whenid):
    when = datetime.datetime(*time.strptime(whenid, "%Y%m%dT%H%M%S")[:6])
    ent = get_object_or_404(Entry.all_entries.select_related(), when=when)
    return redirect(ent.permaurl())

def blogmain(request):
    """ The main blog page. A bunch of recent entries.
    """
    ents = list(Entry.objects.all().order_by('-when').prefetch_related('tags', 'via_set__link')[:24])
    c = {}

    c["jsonld_objs"] = [
        JSONLD["Blog"],
        JSONLD["Person"],
    ]

    add_entries(c, ents)
    c['entries_shown'] = shown = ents[:12]
    features = set()
    for ent in shown:
        features.update(ent.features.split(';'))
    c['features'] = features
    c['entries_listed'] = ents[12:]
    c['title'] = 'Blog'
    c['description'] = "Ned Batchelder's most recent blog posts"
    c['bodyclass'] = 'blog main'
    return render(request, 'blogmain.html', c)

def archiveyear(request, year):
    ents = list(Entry.objects.filter(when__year=int(year)).order_by('-when').prefetch_related('tags'))
    c = {}
    add_entries(c, ents)
    c['type'] = 'year'
    c['year'] = year
    c['title'] = 'Blog: %s' % year
    c['description'] = f"Ned Batchelder's blog posts from the year {year}"
    c['bodyclass'] = 'blog archive year'
    first_entry = Entry.objects.order_by
    if Entry.objects.filter(when__year=int(year)-1)[:1].count() > 0:
        c['prev_year'] = year - 1
    if Entry.objects.filter(when__year=int(year)+1)[:1].count() > 0:
        c['next_year'] = year + 1
    return render(request, 'blogarchive.html', c)

def archivedate(request, month, day):
    date = datetime.datetime(2004, int(month), int(day))
    ents = list(Entry.objects.filter(when__month=date.month, when__day=date.day).order_by('-when').prefetch_related('tags'))
    c = {}
    add_entries(c, ents)
    c['type'] = 'date'
    c['date'] = date
    c['title'] = date.strftime('Blog: %B %-d')
    c['description'] = f"Ned Batchelder's blog posts from {date:%B %-d} of any year"
    c['bodyclass'] = 'blog archive date'
    c['prev_date'] = date - datetime.timedelta(days=1)
    c['next_date'] = date + datetime.timedelta(days=1)
    return render(request, 'blogarchive.html', c)

def archiveall(request):
    ents = list(Entry.objects.all().order_by('-when').prefetch_related('tags'))
    c = {}
    add_entries(c, ents)
    c['type'] = 'complete'
    c['title'] = 'Blog: Complete'
    c['description'] = "All of Ned Batchelder's blog posts since 2002"
    c['bodyclass'] = 'blog archive all'
    return render(request, 'blogarchive.html', c)

def tags(request):
    tags = Tag.objects.annotate(
        num_entries=Count('entry', filter=Q(entry__draft=False)),
    ).order_by(Lower('name'))
    c = {}
    c['tags'] = tags
    c['min_date'] = Entry.objects.all().order_by('when')[0].when
    c['max_date'] = Entry.objects.all().order_by('-when')[0].when
    c['untagged'] = untagged_entries()
    c['title'] = 'Blog: tags'
    c['description'] = "A directory of all of the tags categorizing the blog posts"
    c['bodyclass'] = 'blog tags'
    return render(request, 'alltags.html', c)

def tag(request, slug):
    tag = Tag.objects.get(tag=slug)
    ents = tag.entry_set_no_drafts().order_by('-when').prefetch_related('tags')
    c = {}
    add_entries(c, ents)
    c['tag'] = tag
    c['title'] = 'Blog: #%s' % tag.hashtag
    c['description'] = f"All of the blog posts with the {tag.hashtag} tag"
    c['bodyclass'] = 'blog tag'
    return render(request, 'tags.html', c)

def untagged(request):
    ents = untagged_entries()
    c = {}
    add_entries(c, ents)
    c['title'] = 'Blog: untagged'
    c['description'] = "All of the untagged blog posts"
    c['bodyclass'] = 'blog tag'
    return render(request, 'tags.html', c)

def untagged_entries():
    # There's probably a good ORM way to find untagged entries, but I don't know what it is.
    ents = Entry.objects.all().order_by('-when').prefetch_related('tags')
    ents = [e for e in ents if e.tags.all().count() == 0]
    return ents

def drafts(request):
    ents = list(Entry.drafts.all().order_by('-when').prefetch_related('tags'))
    c = {}
    add_entries(c, ents)
    c['type'] = 'drafts'
    c['title'] = 'Blog: Drafts'
    c['bodyclass'] = 'blog archive all'
    return render(request, 'blogarchive.html', c)

@dataclasses.dataclass
class ClassicSection:
    head: str
    description: str

CLASSICS = {
    "tech": ClassicSection(
        head="Technical",
        description="Technical stuff, mostly Python",
    ),
    "autism": ClassicSection(
        head="Autism parenting",
        description="My experiences with my autistic son",
    ),
    "me": ClassicSection(
        head="About me",
        description="Miscellaneous stuff about me",
    ),
}

def classics_home(request):
    c = {}
    c['title'] = 'Blog: classics'
    c['description'] = "A selection of classic blog posts"
    c['bodyclass'] = 'blog classics'
    c['classics'] = CLASSICS
    return render(request, 'allclassics.html', c)

def classics(request, slug):
    ents = list(Entry.objects.filter(classic=slug).order_by("-when").prefetch_related("tags"))
    c = {}
    add_entries(c, ents)
    classic = CLASSICS[slug]
    c["title"] = f"Blog classics: {classic.head.lower()}"
    c["description"] = f"Classic '{classic.head}' blog posts: {classic.description}"
    c["classic"] = classic
    c["bodyclass"] = "blog classics"
    return render(request, "classics.html", c)

def blog_rss(request):
    """The RSS feed for the whole blog."""
    ents = Entry.objects.all().order_by('-when')[:10]
    c = {}
    c['entries'] = ents
    return render(request, 'rss.xml', c, content_type="application/rss+xml")

def tags_rss(request, tags):
    """An RSS feed for just the tags mentioned in `tags`."""
    c = {}
    c['entries'] = Entry.objects.filter(tags__tag__in=tags).distinct().order_by('-when')[:10]
    return render(request, 'rss.xml', c, content_type="application/rss+xml")

## Article stuff

def article(request, path):
    if settings.STATIC_ROOT:
        maybe_file = os.path.join(settings.STATIC_ROOT, path)
        if os.path.exists(maybe_file) and not os.path.isdir(maybe_file):
            return sendfile(request, os.path.abspath(maybe_file))

    index_path = path.rstrip("/") + "/index.px"
    if path.endswith("/"):
        pxpath = index_path
    else:
        pxpath = path + ".px"
    try:
        a = get_object_or_404(Article, path=pxpath)
    except Http404:
        a = get_object_or_404(Article, path=index_path)
    c = {}
    c['title'] = a.title
    c['url'] = abs_url(a.permaurl())
    c['lang'] = a.lang
    c['copyright'] = a.copyright
    c['meta'] = a.meta
    c['scripts'] = a.scripts.split()
    c['style'] = a.style
    c['features'] = a.features
    edits = list(a.whatwhen_set.all().order_by('when'))
    if edits:
        c['min_date'] = edits[0].when
        c['max_date'] = edits[-1].when
    c['pagebody'] = a.to_html()
    c['description'] = a.description
    c['image'] = abs_url(a.image)
    c['image_alt'] = a.image_alt
    if a.comments:
        c['comments'] = {
            'entryid': a.path.removesuffix(".px") + ".html",
            'url': abs_url(path),
            'title': a.title,
            'lorem': path == "text/lorem.html",
        }
    return render_or_redirect(request, 'article.html', c, a)

def index(request):
    """The main home page."""
    num_entries = 4
    num_tags = 25
    tag_years = 3
    bad_tags = {"me", "site", "mycode"}

    c = {}
    c["title"] = "Ned Batchelder"
    c["description"] = "Ned Batchelder's personal web site, blog, writings, software, math, parenting, autism"
    c["url"] = "https://nedbatchelder.com"

    c["jsonld_objs"] = [
        JSONLD["WebSite"],
        JSONLD["Person"],
    ]

    c['recent_entries'] = list(Entry.objects.all().order_by('-when')[:num_entries])
    now = datetime.datetime.now()
    for recent in c['recent_entries']:
        recent.show_year = (now - recent.when).days > 60

    # Tags to display: the most populated ones, but not "me", "site", etc, and
    # only include tags from the last few years.
    sunset = datetime.datetime.now() - datetime.timedelta(days=tag_years*365)
    tags = (
        Tag.objects
        .filter(entry__when__gt=sunset, entry__draft=False)
        .exclude(tag__in=bad_tags)
        .annotate(num_entries=Count('entry'))
        .order_by('-num_entries', 'tag')
    )[:num_tags]
    tags = sorted(tags, key=lambda t: t.hashtag)
    c['tags'] = tags

    # Blog info
    c['archive_years'] = [ d.year for d in Entry.objects.dates('when', 'year', order='DESC') ]

    title, url, description = 'title', 'url', 'description'
    # Code
    c['code'] = [
        { title: 'Dinghy', url: 'blog/202203/dinghy_digests', description: 'for digesting GitHub activity' },
        { title: 'Scriv', url: 'blog/202009/scriv', description: 'for managing changelogs' },
        { title: 'coverage.py', url: 'https://coverage.readthedocs.io', description: 'for measuring Python code coverage' },
    ]

    # Text
    c['text'] = [
        { title: 'Python Names and Values', url: 'text/names1', description: 'how assignment works' },
        { title: 'Kindling projects', url: 'text/kindling', description: 'small projects for new programmers' },
        { title: 'Pragmatic Unicode', url: 'text/unipain', description: 'how to stop the pain' },
    ]

    return render(request, 'mainpage.html', c)


def summary(request):
    entries = list(Entry.objects.all().order_by('-when')[:10])
    cleaner = bleach.sanitizer.Cleaner(
        tags=set(),
        strip=True,
        strip_comments=True,
        css_sanitizer=bleach.css_sanitizer.CSSSanitizer(allowed_css_properties=[])
    )
    resp = {}
    resp["entries"] = [
        {
            "title": e.title,
            "when_iso": e.when.strftime("%Y%m%d"),
            "description": e.ogdescription(),
            "description_text": cleaner.clean(e.ogdescription()).strip(),
            "url": settings.EXT_BASE + e.permaurl(),
        }
        for e in entries
    ]
    return JsonResponse(resp, json_dumps_params=dict(indent=4))


def crash(request):
    logger.warning("About to crash")
    print("stdout: about to crash")
    raise Exception("Crash requested")


DOCROOT = "public"

def last_resort(request, path):
    """Handle some things .htaccess used to do for us."""
    # Serve index.html for directories in the document root.
    fpath = os.path.join(DOCROOT, path)
    if os.path.isdir(fpath):
        index = os.path.join(fpath, "index.html")
        if os.path.exists(index):
            new = path.rstrip("/") + "/index.html"
            if not path.startswith("/"):
                new = "/" + new
            return redirect(new)

    # Serve static files.
    if settings.STATIC_URL:
        if m := re.fullmatch(r"(.+)__[0-9a-f]+\.(css|js)", path):
            path = f"{m[1]}.{m[2]}"
        return serve_static(request, path=path, document_root=settings.MY_BOGUS_STATIC_DIR)
    else:
        raise Http404(f"Couldn't find {path=}")


def not_found(request, *args, **kwargs):
    """The view function for 404's"""
    resp = article(request, path="err404")
    resp.status_code = 404
    return resp


NED_ID = "https://nedbatchelder.com/#person"
SITE_ID = "https://nedbatchelder.com/#website"
BLOG_ID = "https://nedbatchelder.com/blog#blog"

JSONLD = {o["@type"]: o for o in [
    {
        "@type": "Person",
        "@id": NED_ID,
        "name": "Ned Batchelder",
        "sameAs": [
            "https://github.com/nedbat",
            "https://gitlab.com/nedbat",
            "https://hachyderm.io/@nedbat",
            "https://news.ycombinator.com/user?id=nedbat",
            "https://lobste.rs/~nedbat",
            "https://linkedin.com/in/nedbat",
            "https://orcid.org/0009-0006-2659-884X",
        ],
    },
    {
        "@type": "WebSite",
        "@id": SITE_ID,
        "name": "Ned Batchelder",
        "url": "https://nedbatchelder.com"
    },
    {
        "@type": "Blog",
        "@id": BLOG_ID,
        "name": "Ned Batchelder's Blog",
        "publisher": {
            "@id": NED_ID,
        },
        "url": "https://nedbatchelder.com/blog"
    },
    {
        "@type": "BlogPosting",
        "author": {
            "@id": NED_ID,
        },
        "isPartOf": {
            "@id": BLOG_ID,
        },
    },
]}
