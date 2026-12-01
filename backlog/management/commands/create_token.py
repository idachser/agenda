from django.core.management.base import BaseCommand, CommandError

from backlog import services


class Command(BaseCommand):
    help = (
        "Create a bearer token for /mcp and print it. The token is shown only once; only its "
        "hash is stored."
    )

    def add_arguments(self, parser):
        parser.add_argument("name", help="Label for the token, e.g. the machine it is used on.")

    def handle(self, *args, name, **options):
        try:
            _, raw = services.create_api_token(name)
        except services.ServiceError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(raw)
        self.stderr.write(
            "\nShown only once. Add it to Claude Code (keep it out of shell history, e.g. with "
            "a leading space if your shell ignores such lines):\n"
            "  claude mcp add --transport http --scope user agenda <URL>/mcp "
            '--header "Authorization: Bearer <token>"',
            style_func=lambda text: text,
        )
