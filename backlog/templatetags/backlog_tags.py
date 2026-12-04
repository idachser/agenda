from django import template
from django.urls import reverse
from django.utils.html import conditional_escape, format_html
from django.utils.safestring import mark_safe

register = template.Library()


@register.filter
def link_keys(value, pattern):
    """Escape the text and link the item keys in it, given the context's `key_pattern`."""
    if not pattern:
        return conditional_escape(value)
    text = str(value)
    parts = pattern.split(text)
    # re.split with one group alternates plain text and matched keys.
    return mark_safe(
        "".join(
            format_html(
                '<a href="{}" draggable="false">{}</a>', reverse("item_detail", args=[part]), part
            )
            if index % 2
            else conditional_escape(part)
            for index, part in enumerate(parts)
        )
    )
