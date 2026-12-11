"""Forms only parse and type the request; the services do the real validation."""

from django import forms

from backlog.models import ItemType, Priority, Project, Status

PRIORITY_CHOICES = [("", "—"), *Priority.choices]


class PriorityField(forms.TypedChoiceField):
    def __init__(self, **kwargs):
        super().__init__(
            choices=PRIORITY_CHOICES, coerce=int, empty_value=None, required=False, **kwargs
        )


class ItemEditForm(forms.Form):
    """Hidden initial values let the view save only what the user changed.

    Otherwise saving a form opened earlier would silently revert fields Claude changed
    through MCP in the meantime.
    """

    title = forms.CharField(required=False, show_hidden_initial=True)
    summary = forms.CharField(
        required=False, show_hidden_initial=True, widget=forms.Textarea(attrs={"rows": 8})
    )
    status = forms.ChoiceField(choices=Status.choices, show_hidden_initial=True)
    priority = PriorityField(show_hidden_initial=True)
    waiting_for_me = forms.BooleanField(
        required=False, show_hidden_initial=True, label="Waiting for me"
    )
    work_state = forms.CharField(
        max_length=80, required=False, show_hidden_initial=True, label="Work state"
    )
    project = forms.ChoiceField(show_hidden_initial=True)

    def __init__(self, *args, projects, **kwargs):
        super().__init__(*args, **kwargs)
        choices = [(p.slug, p.name) for p in projects]
        # The project the form was opened with stays a valid choice even if it was archived
        # since, so saving other fields does not fail on the unchanged project.
        opened_with = self.data.get(self.add_initial_prefix("project"))
        if opened_with and opened_with not in {slug for slug, _ in choices}:
            choices.append((opened_with, opened_with))
        self.fields["project"].choices = choices


class ItemCreateForm(forms.Form):
    project = forms.ChoiceField()
    title = forms.CharField(required=False)
    type = forms.ChoiceField(choices=ItemType.choices, initial=ItemType.IDEA)
    priority = PriorityField()
    summary = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 6}))

    def __init__(self, *args, projects, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["project"].choices = [(p.slug, p.name) for p in projects]


class ProjectCreateForm(forms.Form):
    name = forms.CharField(required=False)
    slug = forms.CharField(
        required=False,
        help_text="Leave empty to derive it from the name (needs Latin letters).",
    )
    description = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 4}))
    color = forms.CharField(
        initial=Project._meta.get_field("color").default,
        widget=forms.TextInput(attrs={"type": "color"}),
    )


class NoteForm(forms.Form):
    text = forms.CharField(
        required=False, label="New note", widget=forms.Textarea(attrs={"rows": 3})
    )
