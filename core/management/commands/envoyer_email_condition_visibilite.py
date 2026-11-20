from django.core.management.base import BaseCommand
from django.db.models import Q

from core.choices import ValidationStatus
from core.models import TeacherProfile
from core.utils_emails import send_nouvelle_condition_visibilite_email


class Command(BaseCommand):
    help = (
        "Envoie individuellement l'email annonçant la nouvelle condition de visibilité "
        "(badge 'Formé au suivi pédagogique' obligatoire) aux professeurs validés. "
        "Utilisez --test pour envoyer uniquement à teddywillis222@gmail.com."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--date-limite",
            type=str,
            required=True,
            help='Date limite affichée dans l\'email (ex: "30 novembre 2026").',
        )
        parser.add_argument(
            "--test",
            action="store_true",
            help="Mode test : envoie uniquement en live à teddywillis222@gmail.com.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Simule l'envoi sans envoyer réellement d'emails.",
        )

    def handle(self, *args, **options):
        date_limite = options["date_limite"].strip()
        is_test = options["test"]
        dry_run = options["dry_run"]

        if is_test:
            qs = TeacherProfile.objects.filter(
                Q(email__iexact="teddywillis222@gmail.com")
                | Q(user__email__iexact="teddywillis222@gmail.com")
            ).select_related("user")
            if not qs.exists():
                self.stderr.write(
                    self.style.ERROR("Aucun TeacherProfile trouvé pour teddywillis222@gmail.com.")
                )
                return
            self.stdout.write(self.style.WARNING("MODE TEST : Envoi ciblé uniquement sur teddywillis222@gmail.com"))
        else:
            qs = (
                TeacherProfile.objects.filter(
                    statut_de_validation=ValidationStatus.VALIDE,
                    formation_suivi_terminee=False,
                )
                .select_related("user")
                .order_by("id")
            )

        total = qs.count()
        self.stdout.write(f"Nombre de destinataires ciblés : {total} (Date limite : {date_limite})")

        if dry_run:
            for prof in qs:
                email = prof.email or (prof.user.email if prof.user else "")
                self.stdout.write(f"  [DRY-RUN] -> {prof.prenom} {prof.nom} <{email}>")
            return

        sent = 0
        failed = 0
        for prof in qs:
            ok = send_nouvelle_condition_visibilite_email(prof, date_limite)
            if ok:
                sent += 1
            else:
                failed += 1

        self.stdout.write(
            self.style.SUCCESS(f"Terminé : {sent} email(s) envoyé(s), {failed} échec(s).")
        )
