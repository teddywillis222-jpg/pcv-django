from datetime import timedelta
from django.core.management.base import BaseCommand
from django.utils import timezone

from core.models import Apprenant, Parent
from core.utils_emails import (
    send_rappel_profil_incomplet_apprenant_email,
    send_rappel_profil_incomplet_parent_email,
)


def _enfant_est_incomplet(enfant):
    if not enfant.classe or not enfant.matieres:
        return True
    obj_text = (enfant.objectif_principal or "").strip()
    if not obj_text:
        return True
    if "DIFFICULTÉS:" in obj_text:
        parts = obj_text.split("DIFFICULTÉS:")
        obj_str = parts[0].replace("OBJECTIFS:", "").strip()
        diff_str = parts[1].strip()
        return (not obj_str) or (not diff_str)
    return not bool(enfant.besoin_prioritaire)


def _apprenant_est_incomplet(apprenant):
    has_diff = bool((apprenant.description_difficultes or "").strip())
    has_obj = bool([o for o in (apprenant.objectifs_motivations or []) if str(o).strip()])
    has_core = bool(apprenant.classe and apprenant.quartier_ville_id)
    return not (has_diff and has_obj and has_core)


class Command(BaseCommand):
    help = (
        "Envoie un rappel mensuel par email aux parents et apprenants dont le profil "
        "(difficultés et objectifs notamment) est encore incomplet."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Simule le contrôle sans envoyer d'emails.",
        )

    def handle(self, *args, **options):
        dry_run = options["dry_run"]
        cutoff = timezone.now() - timedelta(days=3)

        parents_relances = 0
        apprenants_relances = 0

        parents = (
            Parent.objects.filter(
                user__is_active=True,
                user__date_joined__lte=cutoff,
            )
            .exclude(user__email="")
            .select_related("user")
            .prefetch_related("enfants")
        )

        for parent in parents:
            enfants_incomplets = [e for e in parent.enfants.all() if _enfant_est_incomplet(e)]
            if not enfants_incomplets:
                continue
            if dry_run:
                noms = ", ".join(e.prenom for e in enfants_incomplets)
                self.stdout.write(f"[DRY-RUN Parent] {parent.user.email} -> {noms}")
                parents_relances += 1
            else:
                if send_rappel_profil_incomplet_parent_email(parent, enfants_incomplets):
                    parents_relances += 1

        apprenants = (
            Apprenant.objects.filter(
                user__is_active=True,
                user__date_joined__lte=cutoff,
            )
            .exclude(user__email="")
            .select_related("user")
        )

        for apprenant in apprenants:
            if not _apprenant_est_incomplet(apprenant):
                continue
            if dry_run:
                self.stdout.write(f"[DRY-RUN Apprenant] {apprenant.user.email}")
                apprenants_relances += 1
            else:
                if send_rappel_profil_incomplet_apprenant_email(apprenant):
                    apprenants_relances += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Rappel profils incomplets terminé : {parents_relances} parent(s) et "
                f"{apprenants_relances} apprenant(s) relancé(s)."
            )
        )
