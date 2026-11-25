"""Helpers for asserting on a screen's own markup.

The Application Shell (``templates/base.html``) wraps every screen with
chrome the screen's tests do not own: the sidebar, the header, and the
shared confirmation dialog. Those pieces make whole-page substring
assertions unreliable in two ways that both bit us in practice:

* ``data-confirm-open`` now appears once for the sidebar's logout trigger
  and once in the dialog's own JavaScript, so a bare ``"data-confirm-open"
  not in html`` can no longer tell you whether *this screen* offers a
  destructive action.
* The dialog's Alpine code contains ``$event``/``$nextTick``, so
  ``"$" not in html`` no longer means "no peso amount on the screen".

Slicing ``#main-content`` out first scopes an assertion to the screen
under test. It is also the element HTMX swaps, so it is exactly the
region a boosted navigation replaces. The shell parsers
(``active_nav_state`` and ``anchor_with_nav_name``) live here too so the
shell suite and every screen that declares an active nav share one
implementation.
"""

from __future__ import annotations

import re

_MAIN_OPEN_RE = re.compile(r'<main\b[^>]*\bid="main-content"[^>]*>', re.DOTALL)
_MAIN_CLOSE = "</main>"
_ACTIVE_NAV_RE = re.compile(r'<main id="main-content"[^>]*\sdata-active-nav="([^"]*)"')

#: Matches an element that really carries the marker attribute. A plain
#: substring search cannot be used because the dialog's own script and the
#: ``[data-confirm-open]`` selector inside it are not triggers.
_TRIGGER_RE = re.compile(r"<[a-zA-Z][^>]*\sdata-confirm-open[\s>]", re.DOTALL)

#: The same trap for the sales export dialog: its document-level click handler
#: queries ``[data-export-open]``, so the bare substring is present on every
#: page that renders the dialog whether or not anything opens it.
_EXPORT_TRIGGER_RE = re.compile(r"<[a-zA-Z][^>]*\sdata-export-open[\s>]", re.DOTALL)


def page_body(markup: str) -> str:
    """Return the ``#main-content`` region of a rendered page.

    Args:
        markup: A full rendered page, as returned by ``response.content``.

    Returns:
        The markup between the opening ``<main>`` and its closing tag, with
        the shell's sidebar, header and dialog excluded.

    Raises:
        AssertionError: If the markup has no ``#main-content`` element, which
            means the caller is not looking at a full shell page.
    """
    open_match = _MAIN_OPEN_RE.search(markup)
    assert open_match is not None, "no #main-content element in the markup"
    start = open_match.end()
    close = markup.find(_MAIN_CLOSE, start)
    assert close != -1, "#main-content is never closed"
    return markup[start:close]


def active_nav_state(markup: str) -> tuple[str, int]:
    """Return ``(active_nav, matching sidebar links)`` from rendered HTML.

    The sidebar highlight is applied client-side by Alpine from the exact
    ``data-nav-name``/``data-active-nav`` pair, so the server-rendered contract
    to assert is: ``<main>`` declares the active nav and exactly one sidebar
    link carries that same name. Shared by the shell suite and the Vendor Home
    suite so neither re-implements the parse.
    """
    match = _ACTIVE_NAV_RE.search(markup)
    assert match is not None, "main#main-content must declare data-active-nav"
    active = match.group(1)
    return active, markup.count(f'data-nav-name="{active}"')


def anchor_with_attribute(markup: str, marker: str) -> str:
    """Return the whole ``<a>`` element containing the literal ``marker``.

    Slices from the opening tag to the closing one so a test can assert the
    link's own attributes without the surrounding cards or sidebar leaking in.
    Shared by the navigation parser below and any screen whose card is one
    link, so the slicing rule exists once.

    Args:
        markup: The markup to search.
        marker: A literal attribute fragment identifying the anchor.

    Returns:
        The complete ``<a>...</a>`` element.
    """
    index = markup.index(marker)
    start = markup.rindex("<a", 0, index)
    end = markup.index("</a>", index) + len("</a>")
    return markup[start:end]


def anchor_with_nav_name(markup: str, nav_name: str) -> str:
    """Return the whole ``<a>`` element carrying ``data-nav-name``.

    Slices from the opening tag to the closing one so a test can assert the
    trigger's own attributes without the sidebar's other anchors leaking in.
    """
    return anchor_with_attribute(markup, f'data-nav-name="{nav_name}"')


def page_head(markup: str) -> str:
    """Return the ``<head>`` region of a rendered page.

    The counterpart to ``page_body``: a script belongs on exactly one side
    of that boundary, so tests pinning *where* the Application Shell ships
    behavior assert it against this slice and against ``page_body``, never
    against the whole document (where both regions would match).

    Args:
        markup: A full rendered page, as returned by ``response.content``.

    Returns:
        Everything up to (but not including) the closing ``</head>`` tag.

    Raises:
        AssertionError: If the markup has no closing head tag, which means
            the caller is not looking at a full shell page.
    """
    head = markup.split("</head>", 1)
    assert len(head) == 2, "markup has no </head> to slice"
    return head[0]


def sidebar_markup(markup: str) -> str:
    """Return the ``#shell-sidebar`` region of a rendered shell page.

    Shell assertions about the brand or the active highlight scope to the
    sidebar rather than the whole document, where the header and the shared
    dialog can contain the same labels. Shared by the shell suite and every
    screen suite that checks the brand.

    Args:
        markup: A full rendered page inside the Application Shell.

    Returns:
        The markup between the opening ``<aside id="shell-sidebar">`` and its
        closing ``</aside>``.

    Raises:
        AssertionError: If the markup has no sidebar region.
    """
    marker = 'id="shell-sidebar"'
    assert marker in markup, "markup has no #shell-sidebar"
    start = markup.index(marker)
    close = markup.find("</aside>", start)
    assert close != -1, "#shell-sidebar is never closed"
    return markup[start:close]


def heading_text(markup: str) -> str:
    """Return the text of the first ``<h1>`` in *markup*.

    Independent authentication pages put the company name above the form and
    keep the page action as the ``h1``; this helper lets a test assert that
    separation without matching the name by substring.

    Args:
        markup: A rendered standalone page or a fragment containing an h1.

    Returns:
        The inner text of the first ``<h1>``.

    Raises:
        AssertionError: If the markup has no ``<h1>``.
    """
    found = re.search(r"<h1[^>]*>(.*?)</h1>", markup, re.DOTALL)
    assert found is not None, "the markup has no h1"
    return found.group(1)


def confirm_trigger_count(markup: str) -> int:
    """Count the confirmation triggers a screen itself renders.

    Counted within ``#main-content`` only, so the sidebar's logout trigger
    and the dialog's own markup never inflate the total. The shell's
    triggers are asserted in ``apps/accounts/tests``; this answers the
    different question a screen's tests ask - "does *this* screen offer a
    destructive action, and only when the permission allows it?".
    """
    return len(_TRIGGER_RE.findall(page_body(markup)))


def submit_button_opening_tag(
    markup: str, *, label: str | None = None, nth: int = 0
) -> str:
    """Return the whole opening tag of a submit button in *markup*.

    Substring assertions on Alpine bindings (``:disabled``, ``@click``)
    are ambiguous on the sale screens: a cart carries a plain confirm, the
    HTMX dialog's accept button and the line-removal control, all
    ``type="submit"``, and the shell adds the sidebar's sign-out. Slicing
    the exact opening tag keeps the assertion bound to the control it
    names.

    Args:
        markup: The markup to search. Pass ``page_body(...)`` for a full
            shell page, or the raw fragment for an HTMX response, so the
            sidebar's own submit button is never the one matched.
        label: The visible text of the button to find. Omit it to address a
            button by position only.
        nth: Zero-based index among the matching submit buttons.

    Returns:
        The complete ``<button ... type="submit" ...>`` opening tag,
        attributes and all, with the label following it when one was given.

    Raises:
        AssertionError: If no submit button matches, so a missing control
            fails loudly instead of leaving the caller asserting on an
            empty string.
    """
    if label is None:
        pattern = r'<button\b[^>]*\btype="submit"[^>]*>'
    else:
        pattern = rf'<button\b[^>]*\btype="submit"[^>]*>\s*{re.escape(label)}'
    matches: list[str] = re.findall(pattern, markup, re.DOTALL)
    assert len(matches) > nth, (
        f"no submit button {f'labelled {label!r} ' if label else ''}"
        f"at position {nth} in the markup"
    )
    return matches[nth]


def form_opening_tag(markup: str, action: str) -> str:
    """Return the opening tag of the form posting to ``action``.

    Some screen contracts live on the form itself rather than on its submit
    control - opting a terminal flow out of the shell's boosted navigation is
    one. Slicing the exact opening tag keeps that assertion bound to the form
    whose ``action`` was named, not to another form that happens to contain
    the same control label.

    Args:
        markup: The markup to search. Pass ``page_body(...)`` for a full shell
            page, or the raw fragment for an HTMX response.
        action: The form's ``action`` URL, exactly as Django renders it.

    Returns:
        The complete ``<form ...>`` opening tag.

    Raises:
        AssertionError: If no form posts to ``action``.
    """
    pattern = rf'<form\b[^>]*\baction="{re.escape(action)}"[^>]*>'
    found = re.search(pattern, markup, re.DOTALL)
    assert found is not None, f"no form posting to {action!r} in the markup"
    return found.group(0)


def input_opening_tag(markup: str, field_id: str) -> str:
    """Return the opening tag of the input whose ``id`` is ``field_id``.

    Form-state assertions (``readonly``, ``aria-invalid``) live on the
    control's own tag; matching by id keeps them bound to the field the test
    names and not to another input that happens to share the attribute.
    """
    pattern = rf'<input\b[^>]*\bid="{re.escape(field_id)}"[^>]*>'
    found = re.search(pattern, markup, re.DOTALL)
    assert found is not None, f"no input with id={field_id!r} in the markup"
    return found.group(0)


def control_opening_tag(markup: str, label: str) -> str:
    """Return the opening tag of the control whose visible text is ``label``.

    ``submit_button_opening_tag`` addresses a ``type="submit"`` button, which
    is enough while a screen's controls are all submits. The receipt's action
    row mixes a submit, a plain button and a link, so the same "bind the
    assertion to the control I named" need has to work for any of the three:
    slicing the whole opening tag (attributes included) keeps each assertion
    on its own control, so a bare ``'window.print()' in row`` would pass even
    if the handler had drifted onto a different button.

    Args:
        markup: The markup to search. Pass ``page_body(...)`` for a full
            shell page, or the raw fragment for an HTMX response, so a
            control belonging to the shell is never the one matched.
        label: The exact visible label of the control to find.

    Returns:
        The control's opening tag, e.g. ``<button type="button" ...>``.

    Raises:
        AssertionError: If no control carries that label, so a renamed or
            removed action fails loudly instead of leaving the caller
            asserting on an empty string.
    """
    pattern = rf"<(a|button)\b[^>]*>\s*{re.escape(label)}\s*</\1>"
    found = re.search(pattern, markup)
    assert found is not None, f"no control labelled {label!r} on the screen"
    tag = found.group(0)
    return tag[: tag.index(">") + 1]


def export_trigger_count(markup: str) -> int:
    """Count the sales-export triggers a screen itself renders.

    Counted within ``#main-content``, like ``confirm_trigger_count``, so only
    the screen's own button is counted. The dialog travels inside that region
    too and its ``@click.document`` handler names the marker attribute, but
    that mention sits inside a quoted JS string (``'[data-export-open]'``),
    which the tag-shaped pattern cannot match.
    """
    return len(_EXPORT_TRIGGER_RE.findall(page_body(markup)))


def opening_tags_with_attribute(markup: str, attribute: str) -> list[str]:
    """Return every opening tag that really declares ``attribute``.

    A bare substring count cannot distinguish an element from the script or
    the comment that names the marker it queries (the same trap documented by
    ``_TRIGGER_RE``/``_EXPORT_TRIGGER_RE`` above). The tag-shaped pattern only
    matches elements, and the lookahead keeps a longer attribute name from
    satisfying a shorter one.

    Args:
        markup: Any rendered HTML, full page or fragment.
        attribute: The exact attribute name, without a value.

    Returns:
        The opening tags carrying the attribute, in document order.
    """
    pattern = rf"<[a-zA-Z][^>]*\s{re.escape(attribute)}(?=[\s=>])[^>]*>"
    return re.findall(pattern, markup, re.DOTALL)
