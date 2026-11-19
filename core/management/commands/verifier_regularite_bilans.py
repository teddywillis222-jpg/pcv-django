from datetime import timedelta
from django.core.management.base import BaseCommand
from django.db import IntegrityError
from django.utils import timezone

from core.choices import StatutGeneral
from core.models import ControleRegulariteSemaine, Engagement, Seance
from core.services_fiabilite import appliquer_regularite_semaine
from core.utils_emails import send_regularite_manquement_email


class Command(BaseCommand):
    help = (
        "Vérifie périodiquement la régularité de création des bilans de séance "
        "par tranche de 7 jours depuis la date_debut (avec tolérance de 48h), "
        "applique les points de fiabilité (-5 pts/bilan manquant, +2 pts si respecté) "
        "et notifie par email les professeurs en manquement."
    )

    def handle(self, *args, **options):
        today = timezone.localdate()
        engagements = (
            Engagement.objects.filter(
                statut_general__in=[StatutGeneral.ENGAGEMENT_FINALISE, StatutGeneral.EN_COURS]
            )
            .exclude(frequence_hebdomadaire="")
            .select_related("professeur", "professeur__user", "parent_apprenant")
        )

        total_controles = 0
        total_manquements = 0
        total_respectes = 0
        total_emails = 0

        for engagement in engagements:
            try:
                attendus = int(engagement.frequence_hebdomadaire)
            except (TypeError, ValueError):
                continue
            if attendus <= 0:
                continue

            anchor_date = engagement.date_debut or (
                engagement.date_finalisation.date() if engagement.date_finalisation else None
            )
            if not anchor_date:
                continue

            week_num = 1
            while True:
                w_start = anchor_date + timedelta(days=(week_num - 1) * 7)
                w_end = w_start + timedelta(days=6)

                # Fenêtre de 7 jours + 48h de tolérance pas encore échue
                if w_end + timedelta(days=2) > today:
                    break

                # Ne pas auditer au-delà d'une date de clôture éventuelle
                if engagement.date_cloture and w_start > engagement.date_cloture.date():
                    break

                if ControleRegulariteSemaine.objects.filter(
                    engagement=engagement, numero_semaine=week_num
                ).exists():
                    week_num += 1
                    continue

                realises = Seance.objects.filter(
                    engagement=engagement,
                    date_seance__gte=w_start,
                    date_seance__lte=w_end,
                ).count()

                manquants = max(0, attendus - realises)
                statut = (
                    ControleRegulariteSemaine.STATUT_MANQUEMENT
                    if manquants > 0
                    else ControleRegulariteSemaine.STATUT_RESPECTE
                )

                try:
                    controle = ControleRegulariteSemaine.objects.create(
                        engagement=engagement,
                        professeur=engagement.professeur,
                        numero_semaine=week_num,
                        date_debut_semaine=w_start,
                        date_fin_semaine=w_end,
                        bilans_attendus=attendus,
                        bilans_realises=realises,
                        bilans_manquants=manquants,
                        statut=statut,
                    )
                except IntegrityError:
                    week_num += 1
                    continue

                appliquer_regularite_semaine(controle)
                total_controles += 1

                if manquants > 0:
                    total_manquements += 1
                    if send_regularite_manquement_email(controle.id):
                        total_emails += 1
                else:
                    total_respectes += 1

                week_num += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Contrôle régularité terminé : {total_controles} semaine(s) auditée(s) "
                f"({total_respectes} respectée(s), {total_manquements} manquement(s), "
                f"{total_emails} email(s) envoyé(s))."
            )
        )
