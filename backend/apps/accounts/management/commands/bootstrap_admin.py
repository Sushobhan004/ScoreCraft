from django.core.management.base import BaseCommand
from apps.accounts.models import AccountStatus, RoleName, User, UserRole
from apps.accounts.services import issue_activation_invitation


class Command(BaseCommand):
    help = "Create an initial SUPER_ADMIN account and output a single-use activation invitation token."

    def add_arguments(self, parser):
        parser.add_argument("--username", required=True)
        parser.add_argument("--email", default="")
        parser.add_argument(
            "--password",
            default="",
            help="Optional initial password for local automated bootstrap; leave empty to use activation link only.",
        )

    def handle(self, *args, **options):
        username = options["username"].strip()
        email = options["email"].strip()
        password = options["password"]

        if User.objects.filter(username=username).exists():
            self.stdout.write(self.style.WARNING(f"User '{username}' already exists."))
            return

        user = User.objects.create_user(
            username=username,
            email=email,
            password=password or None,
            account_status=AccountStatus.ACTIVE if password else AccountStatus.PENDING_ACTIVATION,
            is_staff=True,
        )
        UserRole.objects.create(user=user, role_name=RoleName.SUPER_ADMIN)
        _, raw_token = issue_activation_invitation(user=user, created_by=None)
        self.stdout.write(self.style.SUCCESS(f"Created SUPER_ADMIN '{username}' (id={user.id})."))
        self.stdout.write(f"Single-use activation token: {raw_token}")
