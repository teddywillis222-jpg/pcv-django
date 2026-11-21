from datetime import date
import logging

logger = logging.getLogger(__name__)



from django.contrib.auth import login

from django.contrib.auth.decorators import login_required

from django.shortcuts import redirect, render, get_object_or_404
from django.urls import reverse

from django.http import JsonResponse, HttpResponse

from django.views.decorators.csrf import csrf_exempt

from django.views.decorators.http import require_http_methods

import json

from django.conf import settings

from django.db.models import Avg, Count



from django.db import transaction

from django.utils import timezone

from .forms import (

    ApprenantCreateProfileForm,

    EnfantForm,

    FinalisationCompteForm,

    LoginForm,

    ParentForm,

    SignUpForm,

)

from .choices import TypeAbonnement, StatutGeneral, EngagementType, ValidationStatus, Localisation, CourseMode

from .models import (
    Abonnement, Apprenant, Enfant, Parent, Profile, TeacherProfile,
    Engagement, Message, ProfessorAnnouncement, ProfileReaction, SiteConfiguration
)

from django.db.models import Q


from django.template.loader import render_to_string





def annotate_teachers_with_ratings(queryset):

    """

    Annote un queryset de TeacherProfile avec :

    - Les moyennes d'avis réels ou d'équipe (moyenne_avis, nombre_avis, has_real_reviews)

    - Le badge "Suivi Rigoureux" (suivi_rigoureux) selon la règle d'assiduité par récence :

        * Condition 1 (Seuil) : >= 3 bilans de séances enregistrés au total

        * Condition 2 (Récence) : SI engagement actif (FINALISE), le dernier bilan < 14 jours

                                   SI aucun engagement actif, la règle de récence est ignorée

    """

    from django.db.models.functions import Coalesce, Cast, Now

    from django.db.models import (

        F, Case, When, Value, BooleanField, IntegerField,

        Avg, Count, DecimalField, FloatField, Max, Q, ExpressionWrapper, DurationField

    )

    from django.utils import timezone



    # Seuil : nombre total de bilans de séances (Seance) enregistrés par ce prof

    # Un "bilan" = une Seance dont le champ objectifs est non vide

    nb_bilans_total = Count(

        'engagements__seances',

        filter=Q(engagements__seances__objectifs__gt=''),

        distinct=True

    )



    # Date du dernier bilan rempli (tout engagement confondu)

    date_dernier_bilan = Max(

        'engagements__seances__creee_le',

        filter=Q(engagements__seances__objectifs__gt='')

    )



    # Nombre d'engagements actifs (FINALISE)

    nb_engagements_actifs = Count(

        'engagements',

        filter=Q(engagements__statut_general='FINALISE'),

        distinct=True

    )



    # Date limite : il y a N jours (configurable via settings)

    date_limite_rigueur = timezone.now() - timezone.timedelta(days=settings.SUIVI_RIGOUREUX_JOURS_RECENCE)



    return queryset.annotate(

        real_moyenne=Avg('evaluations_recues__note'),

        real_nombre=Count('evaluations_recues', distinct=True),

        _nb_bilans_total=nb_bilans_total,

        _date_dernier_bilan=date_dernier_bilan,

        _nb_engagements_actifs=nb_engagements_actifs,

    ).annotate(

        moyenne_avis=Coalesce(

            Cast(F('real_moyenne'), DecimalField(max_digits=3, decimal_places=1)),

            F('note_initiale_equipe')

        ),

        nombre_avis=Case(

            When(real_nombre=0, then=Value(1)),

            default=F('real_nombre'),

            output_field=IntegerField()

        ),

        has_real_reviews=Case(

            When(real_nombre=0, then=Value(False)),

            default=Value(True),

            output_field=BooleanField()

        ),

        # Badge "Suivi Rigoureux" :

        # True si :

        #   - Seuil atteint : >= SUIVI_RIGOUREUX_SEUIL_BILANS bilans au total

        #   ET

        #   - Soit aucun engagement actif (on ignore la récence)

        #   - Soit le dernier bilan date de moins de SUIVI_RIGOUREUX_JOURS_RECENCE jours

        suivi_rigoureux=Case(

            # Seuil non atteint â†’ False (nouveaux profs ou profs qui n'ont jamais rempli)

            When(_nb_bilans_total__lt=settings.SUIVI_RIGOUREUX_SEUIL_BILANS, then=Value(False)),

            # Seuil atteint + aucun engagement actif â†’ True (bon passif, pas pénalisé)

            When(_nb_engagements_actifs=0, then=Value(True)),

            # Seuil atteint + engagement actif + dernier bilan récent â†’ True

            When(

                _nb_engagements_actifs__gt=0,

                _date_dernier_bilan__gte=date_limite_rigueur,

                then=Value(True)

            ),

            # Seuil atteint + engagement actif + dernier bilan trop ancien â†’ False

            default=Value(False),

            output_field=BooleanField()

        )

    )





def health_check(request):
    """
    Endpoint ultra-léger dédié au keep-alive (UptimeRobot, Render).
    Retourne instantanément 'OK' sans JAMAIS toucher à la base de données.
    Permet à Render de rester éveillé tout en laissant Neon s'endormir (scale-to-zero).
    """
    return HttpResponse("OK", content_type="text/plain")


def home(request):

    from django.utils import timezone

    import datetime

    

    # Date d'ouverture officielle : 15 Juin 2026

    ouverture_date = timezone.make_aware(datetime.datetime(2026, 6, 15, 0, 0, 0))

    if timezone.now() < ouverture_date:

        return render(request, "core/waiting.html")



    from .choices import ValidationStatus
    from .models import Quartier
    from django.db.models import Q
    from django.conf import settings

    # Matières cibles pour les profils recommandés sur la page d'accueil
    target_matieres_q = (
        Q(matiere_enseignee__icontains="Math") |
        Q(matiere_enseignee__icontains="Anglais") |
        Q(matiere_enseignee__icontains="SVT") |
        Q(matiere_enseignee__icontains="PCT") |
        Q(matiere_enseignee__icontains="Physique")
    )

    # Récupération de la liste des emails recommandés et de test configurés dans settings
    recommended_emails = getattr(settings, 'RECOMMENDED_TEACHER_EMAILS', [])
    test_emails = getattr(settings, 'TEST_ACCOUNT_EMAILS', [])

    top_professeurs = []

    # 1. Priorité aux 4 profils spécifiques choisis pour la vitrine d'accueil
    if recommended_emails:
        recommended_qs = TeacherProfile.objects.select_related('user').filter(
            Q(user__email__in=recommended_emails) | Q(email__in=recommended_emails)
        )
        if test_emails:
            recommended_qs = recommended_qs.exclude(
                Q(user__email__in=test_emails) | Q(email__in=test_emails)
            )
        top_professeurs = list(annotate_teachers_with_ratings(recommended_qs[:4]))

    # 2. Si les 4 profils ne sont pas tous trouvés (ex: environnement local), compléter jusqu'à 4
    if len(top_professeurs) < 4:
        existing_ids = [p.id for p in top_professeurs]
        base_profs_qs = TeacherProfile.objects.select_related('user').filter(
            statut_de_validation=ValidationStatus.VALIDE
        ).filter(target_matieres_q).exclude(id__in=existing_ids)

        if test_emails:
            base_profs_qs = base_profs_qs.exclude(
                Q(user__email__in=test_emails) | Q(email__in=test_emails)
            )

        needed = 4 - len(top_professeurs)
        fillers = list(annotate_teachers_with_ratings(base_profs_qs.order_by('-profil_complet', '?')[:needed]))
        top_professeurs.extend(fillers)

    quartiers_disponibles = Quartier.objects.filter(
        professeurs__statut_de_validation=ValidationStatus.VALIDE
    ).distinct().order_by('ville', 'nom')

    return render(request, "core/home.html", {
        "top_professeurs": top_professeurs,
        "quartiers_disponibles": quartiers_disponibles,
    })



def faq(request):

    """Page FAQ - Questions fréquentes"""

    return render(request, "core/faq.html")



def support(request):

    """Page Support - Aide et assistance"""

    return render(request, "core/support.html")



def cgu(request):

    """Page des Conditions Générales d'Utilisation"""

    return render(request, "core/cgu.html")



def politique_confidentialite(request):

    """Page de la Politique de Confidentialité"""

    return render(request, "core/politique_confidentialite.html")



@login_required

def messagerie(request):

    """Page Messagerie - Liste des discussions avec filtres et recherche intelligente."""

    from .choices import StatutGeneral

    from .models import Conversation, Profile as Role, Profile

    

    # Sécurité Rôle

    try:

        user_profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    # Base Queryset optimisé

    from django.db.models import Q, Count, Max

    

    conversations = Conversation.objects.filter(

        participants=request.user

    ).select_related(

        'professeur__user',

        'parent', 

        'engagement_actif',

        'engagement_actif__professeur',

        'engagement_actif__parent_apprenant',

        'dernier_message_auteur'

    ).prefetch_related(

        'engagement_actif__enfants_concernes',

        'participants'

    ).annotate(

        unread_count=Count(

            'messages', 

            filter=Q(messages__lu=False) & Q(messages__destinataire=request.user)

        )

    ).exclude(masquee_par=request.user)



    # 1. Filtre par onglet (Status)

    tab = request.GET.get('tab', 'toutes')

    

    if tab == 'actives':

        conversations = conversations.filter(engagement_actif__statut_general=StatutGeneral.FINALISE)

    elif tab == 'en_cours':

        conversations = conversations.filter(

            engagement_actif__statut_general__in=[StatutGeneral.EN_ATTENTE, StatutGeneral.CONFIRME, StatutGeneral.EN_COURS]

        )

    elif tab == 'bloquees':

        conversations = conversations.filter(

            engagement_actif__statut_general__in=[StatutGeneral.CONFIRME, StatutGeneral.EN_COURS],

            engagement_actif__paiement_effectue=False

        )

    elif tab == 'terminees':

        conversations = conversations.filter(engagement_actif__statut_general=StatutGeneral.TERMINE)

        

    # Appliquer le filtre d'archivage sur TOUS les onglets sauf "archivees"

    if tab == 'archivees':

        conversations = conversations.filter(archivee_par=request.user)

    else:

        conversations = conversations.exclude(archivee_par=request.user)



    # 2. Recherche intelligente

    search_query = request.GET.get('q', '').strip()

    if search_query:

        conversations = conversations.filter(

            Q(professeur__nom__icontains=search_query) |

            Q(professeur__prenom__icontains=search_query) |

            Q(parent__first_name__icontains=search_query) |

            Q(parent__last_name__icontains=search_query) |

            Q(parent__parent__nom__icontains=search_query) |

            Q(parent__apprenant__nom__icontains=search_query) |

            Q(engagement_actif__enfants_concernes__prenom__icontains=search_query) |

            Q(engagement_actif__matiere__icontains=search_query) |

            Q(engagement_actif__localisation_option__icontains=search_query)

        ).distinct()



    conversations = conversations.order_by('-dernier_message_date', '-date_creation')



    # 3. Traitement des données pour le template (Contextualisation)

    formatted_conversations = []

    for conv in conversations:

        eng = conv.engagement_actif

        # Déterminer le nom, la photo et l'initiale à afficher

        display_initial = "?"

        display_photo = None

        if user_profile.role == Role.ROLE_PARENT or user_profile.role == Role.ROLE_APPRENANT:

            if conv.professeur:

                display_name = f"Prof. {conv.professeur.prenom} {conv.professeur.nom}"

                display_initial = conv.professeur.prenom[0] if conv.professeur.prenom else conv.professeur.nom[0]

            else:

                display_name = "Professeur PCV"

                display_initial = "P"

            if conv.professeur and conv.professeur.photo_de_profil:

                display_photo = conv.professeur.photo_de_profil.url

        else:

            # Pour le prof : Parent de [Enfants] ou Nom Apprenant

            enfants_liste = []

            if eng and eng.enfants_concernes.exists():

                enfants_liste = eng.enfants_concernes.all()

            if not enfants_liste:

                # Chercher un autre engagement dans cette conversation

                for e in conv.engagements.all():

                    if e.enfants_concernes.exists():

                        enfants_liste = e.enfants_concernes.all()

                        break

            if not enfants_liste and hasattr(conv.parent, 'parent'):

                # Prendre le premier enfant du parent par défaut

                enfants_liste = conv.parent.parent.enfants.all()

                

            if enfants_liste:

                enfants_names = ", ".join([e.prenom for e in enfants_liste])

                if len(enfants_names) > 18: enfants_names = enfants_names[:16] + "..."

                display_name = f"Parent de {enfants_names}"

            else:

                if conv.parent and hasattr(conv.parent, 'profile'):

                    if conv.parent.profile.role == Role.ROLE_APPRENANT and hasattr(conv.parent, 'apprenant'):

                        # Le modèle Apprenant n'a pas de prenom, on utilise nom + first_name du User

                        apprenant_nom = conv.parent.apprenant.nom or conv.parent.first_name or conv.parent.username

                        display_name = f"{apprenant_nom}"

                    elif hasattr(conv.parent, 'parent'):

                        display_name = f"Parent {conv.parent.parent.nom}"

                    else:

                        display_name = conv.parent.first_name or "Parent PCV"

                else:

                    display_name = "Utilisateur PCV"

            

            # Initiale basée sur le nom de chaque parent (ou apprenant)
            parent_name = ""
            if conv.parent:
                if hasattr(conv.parent, 'parent') and conv.parent.parent.nom:
                    parent_name = conv.parent.parent.nom.strip()
                elif hasattr(conv.parent, 'apprenant') and conv.parent.apprenant.nom:
                    parent_name = conv.parent.apprenant.nom.strip()
                
                if not parent_name:
                    if conv.parent.last_name:
                        parent_name = conv.parent.last_name.strip()
                    elif conv.parent.first_name:
                        parent_name = conv.parent.first_name.strip()
                    elif conv.parent.username:
                        parent_name = conv.parent.username.strip()

            display_initial = parent_name[0].upper() if parent_name else "P" 

            

            # Photo du parent ou de l'apprenant

            if conv.parent:

                try:

                    if conv.parent.profile.role == Role.ROLE_PARENT:

                        if hasattr(conv.parent, 'parent') and conv.parent.parent.photo_profil:

                            display_photo = conv.parent.parent.photo_profil.url

                    elif conv.parent.profile.role == Role.ROLE_APPRENANT:

                        if hasattr(conv.parent, 'apprenant') and conv.parent.apprenant.photo_de_profil:

                            display_photo = conv.parent.apprenant.photo_de_profil.url

                except Exception:

                    pass



        # Badge Statut & Couleur

        statut_label = ""

        statut_class = "statut-default"

        

        if eng:

            from .choices import StatutGeneral

            if eng.statut_general in [StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE]:

                statut_label = "Actif"

                statut_class = "statut-active"

            elif eng.statut_general == StatutGeneral.TERMINE:

                statut_label = "Terminé"

                statut_class = "statut-finished"

            elif eng.statut_general in [StatutGeneral.EN_ATTENTE, StatutGeneral.CONFIRME, StatutGeneral.EN_COURS, StatutGeneral.ESSAI_PROGRAMME, StatutGeneral.ESSAI_CONFIRME]:

                statut_label = "En cours"

                statut_class = "statut-pending"



        # Blocage Messagerie (SUPPRIMÉ)

        is_blocked = False



        # Backfill du dernier message si le champ est vide (conversations créées avant la correction)

        if not conv.dernier_message_texte:

            last_msg = conv.messages.order_by('-date_envoi').first()

            if last_msg:

                if last_msg.contenu_media:

                    try:

                        is_img = 'image' in last_msg.contenu_media.url

                    except Exception:

                        is_img = False

                    prefix = "📷 Photo" if is_img else "📄 Fichier"

                    conv.dernier_message_texte = f"{prefix} {last_msg.contenu_texte}" if last_msg.contenu_texte else prefix

                else:

                    conv.dernier_message_texte = last_msg.contenu_texte

                conv.dernier_message_date = last_msg.date_envoi

                conv.dernier_message_auteur = last_msg.auteur

                conv.save(update_fields=['dernier_message_texte', 'dernier_message_date', 'dernier_message_auteur'])



        # Non-lus (utilise le compteur annoté pour performance)

        has_unread = conv.unread_count > 0



        formatted_conversations.append({

            'obj': conv,

            'display_name': display_name,

            'statut_label': statut_label,

            'statut_class': statut_class,

            'is_blocked': is_blocked,

            'has_unread': has_unread,

            'engagement': eng,

            'display_photo': display_photo,

            'display_initial': display_initial,

        })



    context = {

        'conversations': formatted_conversations,

        'current_tab': tab,

        'search_query': search_query,

        'role': user_profile.role,

        'ROLE_PROF': Role.ROLE_PROF,

        'ROLE_PARENT': Role.ROLE_PARENT,

        'ROLE_APPRENANT': Role.ROLE_APPRENANT,

        'today': timezone.now().date(),

        'unread_total': sum(1 for c in formatted_conversations if c['has_unread']),

    }



    return render(request, "core/messagerie.html", context)



def recherche(request):

    """Page de recherche des professeurs avec filtres"""



    from .choices import ValidationStatus, CourseMode, Localisation, ClassLevel, SupportCategory, Matiere

    professeurs = TeacherProfile.objects.select_related('user').prefetch_related('quartiers_couverts').filter(
        statut_de_validation=ValidationStatus.VALIDE
    )

    

    # Récupération des paramètres de recherche

    matiere = request.GET.get('matiere', '').strip()

    localisation = request.GET.get('localisation', '').strip()

    classe = request.GET.get('classe', '').strip()

    prix = request.GET.get('prix', '').strip()

    mode = request.GET.get('mode', '').strip()

    soutien = request.GET.get('soutien', '').strip()



    if matiere:

        professeurs = professeurs.filter(matiere_enseignee__icontains=matiere)

    if localisation:

        professeurs = professeurs.filter(quartiers_couverts__id=localisation)

    if classe:
        from django.db.models import Case, When, Value, BooleanField
        accent_map = {
            '6ème': '6EME', '5ème': '5EME', '4ème': '4EME', '3ème': '3EME',
            '2nde Littéraire': '2NDE_LIT', '1ère Littéraire': '1ERE_LIT', 'Tle Littéraire': 'TLE_LIT',
            '2nde Scientifique': '2NDE_SCI', '1ère Scientifique': '1ERE_SCI', 'Tle Scientifique': 'TLE_SCI',
        }
        classe_code = accent_map.get(classe, classe)
        professeurs = professeurs.filter(
            Q(classes_expertise__icontains=classe) | Q(classes_enseignees__icontains=classe) |
            Q(classes_expertise__icontains=classe_code) | Q(classes_enseignees__icontains=classe_code)
        ).annotate(
            is_expert_classe=Case(
                When(Q(classes_expertise__icontains=classe) | Q(classes_expertise__icontains=classe_code), then=Value(True)),
                default=Value(False),
                output_field=BooleanField()
            )
        )

    if mode:
        professeurs = professeurs.filter(modes_de_cours__icontains=mode)

    if soutien:
        professeurs = professeurs.filter(categories_de_soutien__icontains=soutien)

    if prix:
        thresholds = [int(t) for t in settings.PRICE_THRESHOLDS]
        matching_prof_ids = []
        for p in professeurs:
            eff_price = p.tarif_minimum if p.tarif_minimum is not None else p.tarif_horaire
            if eff_price is not None:
                try:
                    val = float(eff_price)
                    if prix == f"0-{thresholds[0]}" and val < thresholds[0]:
                        matching_prof_ids.append(p.id)
                    elif prix == f"{thresholds[0]}-{thresholds[1]}" and thresholds[0] <= val <= thresholds[1]:
                        matching_prof_ids.append(p.id)
                    elif prix == f"{thresholds[1]}-{thresholds[2]}" and thresholds[1] <= val <= thresholds[2]:
                        matching_prof_ids.append(p.id)
                    elif prix == f"{thresholds[2]}+" and val > thresholds[2]:
                        matching_prof_ids.append(p.id)
                except (ValueError, TypeError):
                    pass
        professeurs = professeurs.filter(id__in=matching_prof_ids)



    # 3. Annotation des ratings + badge Suivi Rigoureux via le helper centralisé

    professeurs = annotate_teachers_with_ratings(professeurs)



    # 4. Tri des résultats

    sort_by = request.GET.get('sort', '').strip()

    if sort_by == 'recent_active':

        professeurs = professeurs.order_by('-user__last_login', '-id')

    else:

        # Ordre par défaut : Expert de la classe (si recherchée) > Certifiés > Suivi rigoureux > Complétion > Moyenne > Récent

        sort_args = []
        if classe:
            sort_args.append('-is_expert_classe')

        sort_args.extend([
            '-formation_suivi_terminee',
            '-score_fiabilite',
            '-user__last_login',
            '-moyenne_avis',
            '-profil_complet',
        ])
        professeurs = professeurs.order_by(*sort_args)



    # Contexte Parent/Enfants

    parent_children = []

    parent_children_json = "[]"

    if request.user.is_authenticated and hasattr(request.user, 'parent'):

        parent_children = list(request.user.parent.enfants.all().values('id', 'prenom'))

        parent_children_json = json.dumps(parent_children)



    # --- SEO Dynamique ---

    seo_title = "Rechercher un professeur particulier au Bénin | ProfChezVous"

    seo_description = "Trouvez le professeur idéal pour vos cours à domicile au Bénin. Sélectionnez votre matière, votre quartier et votre niveau."



    localisation_name = ""
    if localisation:
        from .models import Quartier
        try:
            q = Quartier.objects.get(id=localisation)
            localisation_name = q.nom
        except Quartier.DoesNotExist:
            pass

    if matiere and localisation_name:

        seo_title = f"Meilleurs Professeurs de {matiere} à {localisation_name} | ProfChezVous"

        seo_description = f"Découvrez nos professeurs de {matiere} certifiés disponibles à {localisation_name}. Soutien scolaire de qualité à domicile."

    elif matiere:

        seo_title = f"Cours particuliers de {matiere} au Bénin | ProfChezVous"

        seo_description = f"Trouvez un professeur de {matiere} compétent pour des cours à domicile partout au Bénin. Tous niveaux."

    elif localisation_name:

        seo_title = f"Professeurs particuliers à {localisation_name} | ProfChezVous"

        seo_description = f"Besoin d'un prof à {localisation_name} ? Découvrez notre sélection d'enseignants vérifiés pour vos enfants."



    context = {

        'professeurs': professeurs,

        'matiere': matiere,

        'localisation': localisation,
        
        'localisation_name': localisation_name,

        'classe': classe,

        'prix': prix,

        'mode': mode,

        'soutien': soutien,

        'sort_by': sort_by,

        'parent_children': parent_children,

        'parent_children_json': parent_children_json,

        'seo_title': seo_title,

        'seo_description': seo_description,

        'searched_quartier_id': int(localisation) if localisation else None,
    }

    # Quartiers dynamiques : seulement ceux avec au moins un prof validé
    from .models import Quartier
    context['quartiers_disponibles'] = Quartier.objects.filter(
        professeurs__statut_de_validation=ValidationStatus.VALIDE
    ).distinct().order_by('ville', 'nom')

    

    return render(request, "core/recherche.html", context)





def send_activation_email(request, user, next_url=None):

    from django.contrib.auth.tokens import default_token_generator

    from django.utils.http import urlsafe_base64_encode

    from django.utils.encoding import force_bytes

    from django.urls import reverse

    from django.core.mail import send_mail

    from django.conf import settings

    

    token = default_token_generator.make_token(user)

    uid = urlsafe_base64_encode(force_bytes(user.pk))

    link = request.build_absolute_uri(

        reverse('activate_account', kwargs={'uidb64': uid, 'token': token})

    )

    if next_url:
        import urllib.parse
        link += '?next=' + urllib.parse.quote(next_url)

    

    # Remplacement sécurisé par https en production si nécessaire

    if 'profchezvousapp.com' in link and link.startswith('http://'):

        link = link.replace('http://', 'https://')

    

    sujet = "Activation de votre compte Prof Chez Vous"

    message = f"Bonjour {user.first_name or user.username},\n\nMerci de vous être inscrit(e) sur Prof Chez Vous.\n\nVeuillez cliquer sur le lien suivant pour activer votre compte :\n{link}\n\nÀ très vite,\nL'équipe Prof Chez Vous."

    

    try:

        send_mail(

            subject=sujet,

            message=message,

            from_email=settings.DEFAULT_FROM_EMAIL,

            recipient_list=[user.email],

            fail_silently=False,

        )

        return True

    except Exception as e:

        import logging

        logging.getLogger(__name__).error(f"Erreur d'envoi d'email à {user.email}: {e}")

        return False





def signup(request):

    if request.user.is_authenticated:

        return redirect("post_signup_redirect")



    next_url = request.POST.get('next') or request.GET.get('next')



    if request.method == "POST":

        form = SignUpForm(request.POST)

        if form.is_valid():

            user = form.save(commit=False)

            user.is_active = False  # Désactivation jusqu'à validation de l'email

            user.save()

            

            role = form.cleaned_data["role"]
            telephone = form.cleaned_data["telephone"]
            
            Profile.objects.create(user=user, role=role, telephone=telephone)
            
            # --- Création automatique du Profil Parent ---
            if role == Profile.ROLE_PARENT:
                from .models import Parent
                Parent.objects.get_or_create(user=user)
            elif role == Profile.ROLE_APPRENANT:
                from .models import Apprenant
                Apprenant.objects.get_or_create(user=user)

            # Création automatique d'abonnement (Standard, 2000f)
            Abonnement.objects.create(

                user=user,

                type_abonnement=TypeAbonnement.STANDARD,

                prix=f"{settings.DEFAULT_ENGAGEMENT_PRICE}{settings.DEFAULT_CURRENCY} par engagement",

                date_debut=date.today(),

            )

            

            # --- Génération et envoi du token ---

            send_activation_email(request, user, next_url=next_url)

            

            # --- Rattachement au programme ambassadeur ---
            if role == Profile.ROLE_PROF:
                referral_id = request.COOKIES.get('pcv_referral_id') or request.session.get('referral_id')
                if referral_id:
                    try:
                        from referrals.models import Referral
                        referral = Referral.objects.get(id=referral_id)
                        if referral.status == 'VISITED' and referral.referred_teacher is None:
                            referral.referred_teacher = user
                            referral.status = 'ACCOUNT_CREATED'
                            from django.utils import timezone
                            referral.account_created_at = timezone.now()
                            referral.save()
                    except Exception:
                        pass
                        
            request.session['verification_email_sent'] = user.email

            

            if next_url:

                request.session['post_activation_redirect'] = next_url

                

            response = redirect("login")
            if 'referral_id' in request.session:
                del request.session['referral_id']
            response.delete_cookie('pcv_referral_id')
            return response

    else:

        form = SignUpForm()



    return render(request, "core/signup.html", {

        "form": form,

        "redirect_field_name": "next",

        "redirect_field_value": next_url

    })





def resend_activation_view(request):

    from django.contrib.auth.models import User

    from django.contrib import messages

    

    if request.method == "POST":

        email = request.POST.get("email")

        if email:

            user = User.objects.filter(email=email).first()

            if user:

                if user.is_active:

                    messages.info(request, "Ce compte est déjà activé. Vous pouvez vous connecter.")

                    return redirect("login")

                else:

                    send_activation_email(request, user)

                    messages.success(request, "Un nouveau lien d'activation vous a été envoyé par e-mail.")

                    return redirect("login")

            else:

                messages.success(request, "Si ce compte existe et n'est pas encore activé, un nouveau lien d'activation vous a été envoyé.")

                return redirect("login")

                

    return render(request, "core/resend_activation.html")





def activate_account(request, uidb64, token):

    from django.contrib.auth.models import User

    from django.contrib.auth.tokens import default_token_generator

    from django.utils.http import urlsafe_base64_decode

    from django.utils.encoding import force_str

    from django.contrib import messages

    from django.contrib.auth import login

    

    try:

        uid = force_str(urlsafe_base64_decode(uidb64))

        user = User.objects.get(pk=uid)

    except (TypeError, ValueError, OverflowError, User.DoesNotExist):

        user = None



    if user is not None and default_token_generator.check_token(user, token):

        user.is_active = True

        user.save()

        messages.success(request, "Votre compte a été activé avec succès. Bienvenue !")

        login(request, user, backend='django.contrib.auth.backends.ModelBackend')

        

        # Redirection : priorité session > query string > fallback
        post_activation_redirect = (
            request.session.pop('post_activation_redirect', None)
            or request.GET.get('next')
        )

        if post_activation_redirect:

            return redirect(post_activation_redirect)

            

        return redirect("post_signup_redirect")

    else:

        messages.error(request, "Le lien d'activation est invalide ou a expiré.")

        return redirect("home")





def login_view(request):

    next_url = request.POST.get('next') or request.GET.get('next')

    

    if request.user.is_authenticated:

        if next_url:

            return redirect(next_url)

        return redirect("post_signup_redirect")



    if request.method == "POST":

        form = LoginForm(request, data=request.POST)

        if form.is_valid():

            user = form.get_user()

            from django.contrib import messages

            messages.success(request, f"Heureux de vous revoir, {user.first_name} !")

            from django.contrib.auth import login

            login(request, user)

            

            if next_url:

                return redirect(next_url)

            return redirect("post_signup_redirect")

    else:

        form = LoginForm()



    verification_email_sent = request.session.pop('verification_email_sent', None)



    return render(request, "core/login.html", {

        "form": form,

        "redirect_field_name": "next",

        "redirect_field_value": next_url,

        "verification_email_sent": verification_email_sent

    })





def finalisation_compte(request):

    """Page pour finaliser le compte (rôle + nom) après Google Login."""

    if not request.user.is_authenticated:

        return redirect("login")



    try:

        profile = request.user.profile

        # Si profil complet, rediriger

        if profile.role and request.user.first_name:

            return redirect("post_signup_redirect")

    except Profile.DoesNotExist:

        pass



    if request.method == "POST":

        form = FinalisationCompteForm(request.POST)

        if form.is_valid():

            request.user.first_name = form.cleaned_data["nom_complet"].strip()

            request.user.save()

            role = form.cleaned_data["role"]

            telephone = form.cleaned_data["telephone"]

            profile, _ = Profile.objects.get_or_create(user=request.user, defaults={"role": role, "telephone": telephone})

            if profile.role != role or profile.telephone != telephone:

                profile.role = role

                profile.telephone = telephone

                profile.save()

            if not request.user.abonnements.exists():

                Abonnement.objects.create(

                    user=request.user,

                    type_abonnement=TypeAbonnement.STANDARD,

                    prix=f"{settings.DEFAULT_ENGAGEMENT_PRICE}{settings.DEFAULT_CURRENCY} par engagement",

                    date_debut=date.today(),

                )

            return redirect("post_signup_redirect")

    else:

        initial = {"nom_complet": request.user.first_name or ""}

        try:

            initial["role"] = request.user.profile.role

        except Profile.DoesNotExist:

            pass

        form = FinalisationCompteForm(initial=initial)



    return render(request, "core/finalisation_compte.html", {"form": form})





def post_signup_redirect(request):

    """

    Redirection intelligente après connexion ou inscription.

    Vérifie l'existence du profil métier (Prof, Parent, Apprenant) pour orienter l'utilisateur.

    """

    if not request.user.is_authenticated:

        return redirect("home")



    # 1. Staff / Admin

    if request.user.is_staff or request.user.is_superuser:

        return redirect("/admin/")



    # 2. Récupération du profil de base

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        # Cas rare si le signal n'a pas fonctionné

        return redirect("home")



    # 3. Logique de redirection directe par rôle

    

    # --- RÔLE : PROFESSEUR ---

    if profile.role == Profile.ROLE_PROF:

        teacher = getattr(request.user, "teacher_profile", None)

        if teacher:

            from .choices import ValidationStatus

            if teacher.statut_de_validation == ValidationStatus.VALIDE:

                return redirect("prof_dashboard")

            return redirect("prof_attente_dashboard")

        return redirect("prof_create_profile")



    # --- RÔLE : PARENT ---

    elif profile.role == Profile.ROLE_PARENT:

        # Profilage progressif : le parent n'a plus besoin de compléter de profil

        return redirect("parent_dashboard")



    # --- RÔLE : APPRENANT (Élève autonome) ---
    elif profile.role == Profile.ROLE_APPRENANT:
        # Profilage progressif : l'apprenant n'a plus besoin de compléter de profil
        return redirect("apprenant_dashboard")



    # Par défaut

    return redirect("home")





from .forms import TeacherProfileForm, TeacherVideoPresentationForm



def prof_intro(request):

    return render(request, "core/prof_intro.html")



@login_required

def prof_create_profile(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_PROF:

        return redirect("home")



    teacher_instance = getattr(request.user, "teacher_profile", None)

    

    from .choices import ValidationStatus

    if teacher_instance:

        if teacher_instance.statut_de_validation == ValidationStatus.VALIDE:

            return redirect("prof_dashboard")

        elif teacher_instance.statut_de_validation != ValidationStatus.INCOMPLET:

            return redirect("prof_attente_dashboard")



    if request.method == "POST":

        form = TeacherProfileForm(request.POST, request.FILES, instance=teacher_instance)

        if form.is_valid():

            teacher = form.save(commit=False)

            teacher.user = request.user

            teacher.telephone_whatsapp = request.user.profile.telephone

            

            # Gestion intelligente du nom (Allauth split ou Nom complet)

            full_name = request.user.get_full_name() or request.user.first_name or request.user.username

            if " " in full_name and not request.user.last_name:

                teacher.prenom, teacher.nom = full_name.split(" ", 1)

            else:

                teacher.prenom = request.user.first_name

                teacher.nom = request.user.last_name or " "



            teacher.statut_de_validation = ValidationStatus.EN_ATTENTE

            teacher.message_admin = ""

            teacher.save()

            form.save_m2m()  # Sauvegarde des M2M (quartiers_couverts, etc.)

            from .models import Diplome

            diplomes_files = request.FILES.getlist('diplomes_fichiers')

            diplomes_noms = request.POST.getlist('diplomes_noms')

            for index, file in enumerate(diplomes_files):

                nom_diplome = diplomes_noms[index] if index < len(diplomes_noms) else file.name

                Diplome.objects.create(teacher=teacher, nom_diplome=nom_diplome, fichier_preuve=file)



            return redirect("prof_attente_dashboard")

    else:

        initial = {

            "nom": f"{request.user.first_name} {request.user.last_name}".strip(),

            "email": request.user.email,

            "telephone_whatsapp": request.user.profile.telephone

        }

        form = TeacherProfileForm(instance=teacher_instance, initial=initial)



    return render(request, "core/prof_create_profile.html", {

        "form": form,

        "teacher_instance": teacher_instance

    })





@login_required

def prof_attente_dashboard(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_PROF:

        return redirect("home")



    teacher_instance = getattr(request.user, "teacher_profile", None)

    if not teacher_instance:

        return redirect("prof_create_profile")



    from .choices import ValidationStatus

    

    # On ne redirige plus automatiquement pour permettre d'afficher le message de succès sur cette page

    # if teacher_instance.statut_de_validation == ValidationStatus.VALIDE:

    #     return redirect("prof_dashboard")



    if request.method == "POST":

        from django.contrib import messages

        presentation = request.POST.get("presentation", "").strip()

        methodologie = request.POST.get("methodologie", "").strip()

        exp_str = request.POST.get("annees_d_experience", "").strip()

        disponibilites = request.POST.getlist("disponibilites")

        

        errors = []

        if len(presentation) < 800:

            errors.append("La présentation doit contenir au moins 150 mots (env. 800 caractères).")

        if len(methodologie) < 800:

            errors.append("La méthodologie doit contenir au moins 150 mots (env. 800 caractères).")

            

        try:

            exp_val = int(exp_str)

            if exp_val < 0:

                errors.append("L'expérience ne peut pas être négative.")

        except ValueError:

            errors.append("Les années d'expérience doivent être un nombre entier valide.")



        if errors:

            for error in errors:

                messages.error(request, error)

        else:

            teacher_instance.presentation = presentation

            teacher_instance.methodologie = methodologie

            teacher_instance.annees_d_experience = exp_val

            teacher_instance.grille_disponibilites = disponibilites

            teacher_instance.save()

            messages.success(request, "Votre vitrine a été mise à jour avec succès !")

            

        return redirect("prof_attente_dashboard")



    # Calcul pourcentage complétion

    completion = teacher_instance.completion_percentage

    jours = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]

    

    return render(request, "core/prof_attente_dashboard.html", {

        "teacher": teacher_instance,

        "completion": completion,

        "jours": jours

    })





@login_required

def prof_edit_profile(request):

    """Page d'édition du profil pour le professeur (Workflow complet)"""

    try:

        profile = request.user.profile

        teacher = request.user.teacher_profile

    except (Profile.DoesNotExist, TeacherProfile.DoesNotExist):

        return redirect("home")



    if profile.role != Profile.ROLE_PROF:

        return redirect("home")



    if request.method == "POST":

        form = TeacherProfileForm(request.POST, request.FILES, instance=teacher, is_editing=True)

        if form.is_valid():

            teacher = form.save(commit=False)

            teacher.grille_disponibilites = request.POST.getlist("disponibilites")

            teacher.save()

            # On sauvegarde aussi les relations many-to-many du formulaire

            form.save_m2m()

            return redirect("prof_dashboard")

    else:

        form = TeacherProfileForm(instance=teacher, is_editing=True)



    jours = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]



    return render(request, "core/prof_edit_profile.html", {

        "form": form,

        "teacher": teacher,

        "jours": jours,

        "localisation_choices": Localisation.CHOICES

    })





@login_required

def prof_video_presentation(request):
    """Page de gestion et de soumission multi-vidéos YouTube du professeur."""
    from .forms import TeacherVideoSubmissionForm
    from .models import TeacherVideo
    from django.contrib import messages

    try:
        profile = request.user.profile
        teacher = request.user.teacher_profile
    except (Profile.DoesNotExist, TeacherProfile.DoesNotExist):
        return redirect("home")

    if profile.role != Profile.ROLE_PROF:
        return redirect("home")

    site_config = SiteConfiguration.get_solo()
    if not site_config.allow_teacher_video_submissions:
        messages.warning(request, "La soumission et la gestion des vidéos de présentation sont temporairement désactivées par l'administration.")
        return redirect("prof_dashboard")

    if request.method == "POST":
        form = TeacherVideoSubmissionForm(request.POST)
        if form.is_valid():
            video = form.save(teacher=teacher)
            messages.success(
                request,
                "Votre vidéo a été soumise avec succès ! Elle est désormais en cours d'examen par notre équipe. "
                "Vous recevrez une notification par email dès qu'elle sera validée."
            )
            return redirect("prof_video_presentation")
        else:
            messages.error(request, "Une erreur est survenue lors de la soumission de votre lien vidéo.")
    else:
        form = TeacherVideoSubmissionForm()

    # Liste ordonnée des vidéos du professeur
    videos = teacher.videos.all().order_by("-date_soumission")

    from django.core.cache import cache
    guide_video = cache.get("guide_video_prof")
    if guide_video is None:
        from .models import RessourceProfesseur
        from django.db.models import Q
        guide_video = RessourceProfesseur.objects.filter(actif=True).filter(
            Q(titre__icontains="vidéo") | Q(titre__icontains="video")
        ).first()
        cache.set("guide_video_prof", guide_video if guide_video else False, 86400)
    elif guide_video is False:
        guide_video = None

    return render(request, "core/prof_video_presentation.html", {
        "form": form,
        "teacher": teacher,
        "videos": videos,
        "ValidationStatus": ValidationStatus,
        "guide_video": guide_video,
    })


@login_required
def prof_delete_video(request, video_id):
    """Permet au professeur de supprimer une de ses vidéos."""
    from .models import TeacherVideo
    from django.contrib import messages

    if request.method == "POST":
        try:
            teacher = request.user.teacher_profile
            video = TeacherVideo.objects.get(id=video_id, teacher=teacher)
            video.delete()
            messages.success(request, "La vidéo a été supprimée avec succès.")
        except (TeacherProfile.DoesNotExist, TeacherVideo.DoesNotExist):
            messages.error(request, "Vidéo introuvable ou action non autorisée.")

    return redirect("prof_video_presentation")


def get_or_create_engagement_conversation(engagement):
    """
    Assure qu'une conversation existe et est correctement liée à l'engagement.
    Permet de rattraper les engagements confirmés ou finalisés sans conversation liée.
    """
    if engagement.conversation_id:
        return engagement.conversation
    if not engagement.professeur or not engagement.parent_apprenant:
        return None
    from .models import Conversation
    from .choices import ConversationStatus

    conv = Conversation.objects.filter(
        professeur=engagement.professeur,
        parent=engagement.parent_apprenant
    ).first()

    if not conv:
        conv = Conversation.objects.create(
            professeur=engagement.professeur,
            parent=engagement.parent_apprenant,
            statut_conversation=ConversationStatus.ENGAGEMENT_EN_COURS,
            engagement_actif=engagement
        )
        conv.participants.add(engagement.professeur.user, engagement.parent_apprenant)
    else:
        if not conv.engagement_actif:
            conv.engagement_actif = engagement
            conv.save(update_fields=['engagement_actif'])
        if engagement.professeur.user not in conv.participants.all():
            conv.participants.add(engagement.professeur.user)
        if engagement.parent_apprenant not in conv.participants.all():
            conv.participants.add(engagement.parent_apprenant)

    engagement.conversation = conv
    engagement.save(update_fields=['conversation'])
    return conv


@login_required
def prof_dashboard(request):
    try:
        profile = request.user.profile
    except Profile.DoesNotExist:
        return redirect("finalisation_compte")

    if profile.role != Profile.ROLE_PROF:
        return redirect("home")
        
    try:
        teacher = request.user.teacher_profile
    except TeacherProfile.DoesNotExist:
        return redirect("prof_create_profile")

    # 1. Gestion des Engagements
    engagements_base = teacher.engagements.select_related(
        'parent_apprenant', 'parent_apprenant__profile', 'parent_apprenant__apprenant', 'conversation'
    ).prefetch_related(
        'enfants_concernes'
    ).order_by("-date_creation")
    
    engs_tous = list(engagements_base)
    
    for eng in engs_tous:
        eng.check_and_update_essai_status()
        if eng.statut_general in [StatutGeneral.CONFIRME, StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE] and not eng.conversation_id:
            eng.conversation = get_or_create_engagement_conversation(eng)

    

    engs_essais_programmes = [e for e in engs_tous if e.statut_general == StatutGeneral.ESSAI_PROGRAMME]

    engs_essais_confirmes = [e for e in engs_tous if e.statut_general in [StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]]

    engs_finalises = [e for e in engs_tous if e.statut_general == StatutGeneral.FINALISE]

    engs_termines = [e for e in engs_tous if e.statut_general == StatutGeneral.TERMINE]



    # 2. Statistiques dynamiques (calculées en mémoire pour éviter d'autres requêtes)

    nb_actifs = sum(1 for e in engs_tous if e.statut_general == StatutGeneral.FINALISE and e.type_engagement != EngagementType.ESSAI)

    nb_termines = sum(1 for e in engs_tous if e.statut_general == StatutGeneral.TERMINE and e.type_engagement != EngagementType.ESSAI)

    

    # 3. Centre de Notifications (Messages non lus)

    unread_messages_count = Message.objects.filter(

        destinataire=request.user,

        lu=False

    ).count()



    # 4. Parents Favoris

    parents_favoris = teacher.parents_favoris.all()



    context = {

        "teacher": teacher,

        "engs_essais_programmes": engs_essais_programmes,

        "engs_essais_confirmes": engs_essais_confirmes,

        "engs_finalises": engs_finalises,

        "engs_termines": engs_termines,

        "engs_tous": engs_tous,

        "unread_count": unread_messages_count,

        "parents_favoris": parents_favoris,

        "completion": teacher.completion_percentage,

        "nb_actifs": nb_actifs,

        "nb_termines": nb_termines,

        "badge_essais_programmes": len(engs_essais_programmes),

        "badge_essais_confirmes": len(engs_essais_confirmes),

        "show_welcome_popup": not request.user.profile.a_vu_popup_bienvenue,
        "show_visite_guidee": not teacher.a_vu_visite_guidee,

    }



    # Annonce

    announcement = ProfessorAnnouncement.objects.filter(is_active=True, target_audience__in=['PROF', 'ALL']).order_by('-created_at').first()

    if announcement and not announcement.dismissed_by.filter(id=request.user.id).exists():

        context['announcement'] = announcement



    # Statistiques Ambassadeur

    ambassador_stats = None

    if teacher.statut_de_validation == 'APPROVED':

        from referrals.models import Ambassador, Referral, Reward, ReferralProgram

        ambassador, _ = Ambassador.objects.get_or_create(user=request.user)

        

        referrals = Referral.objects.filter(referrer=request.user)

        rewards_pending = Reward.objects.filter(teacher=request.user, status='PENDING')

        rewards_paid = Reward.objects.filter(teacher=request.user, status='PAID')

        

        ambassador_stats = {

            'ambassador': ambassador,

            'visits_count': referrals.exclude(visited_at__isnull=True).count(),

            'accounts_count': referrals.filter(status__in=['ACCOUNT_CREATED', 'PROFILE_COMPLETED', 'UNDER_REVIEW', 'VERIFIED', 'REWARD_PENDING', 'REWARD_PAID']).count(),

            'profiles_completed_count': referrals.filter(status__in=['PROFILE_COMPLETED', 'UNDER_REVIEW', 'VERIFIED', 'REWARD_PENDING', 'REWARD_PAID']).count(),

            'verified_count': referrals.filter(status__in=['VERIFIED', 'REWARD_PENDING', 'REWARD_PAID']).count(),

            'total_pending_amount': sum([r.amount for r in rewards_pending]) if rewards_pending else 0,

            'total_paid_amount': sum([r.amount for r in rewards_paid]) if rewards_paid else 0,

            'current_reward': ReferralProgram.get_current_amount(),

            'referrals': referrals.exclude(status='PENDING').order_by('-created_at')[:10],

            'rewards': Reward.objects.filter(teacher=request.user).order_by('-created_at')[:10]

        }

    context['ambassador_stats'] = ambassador_stats
    context['site_config'] = SiteConfiguration.get_solo()

    from django.db.models import Sum
    from .models import OperationScoreFiabilite
    ops = OperationScoreFiabilite.objects.filter(professeur=teacher, statut='VALIDE').values('type_operation').annotate(total=Sum('points'))
    stats_fiabilite = {
        'JOURNAL': 0,
        'REACTIVITE': 0,
        'ENGAGEMENT_TERMINE': 0,
        'AVIS': 0,
    }
    for op in ops:
        stats_fiabilite[op['type_operation']] = op['total'] or 0
    context['stats_fiabilite'] = stats_fiabilite

    return render(request, "core/prof_dashboard.html", context)





@login_required

def parent_create_profile(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_PARENT:

        return redirect("home")



    parent_instance = getattr(request.user, "parent", None)

    if parent_instance and parent_instance.enfants.exists():

        return redirect("parent_dashboard")



    if request.method == "POST":

        parent_form = ParentForm(request.POST, request.FILES, instance=parent_instance)

        enfant_form = EnfantForm(request.POST)

        if parent_form.is_valid() and enfant_form.is_valid():

            if not parent_instance:

                parent_instance = parent_form.save(commit=False)

                parent_instance.user = request.user

                parent_instance.numero_whatsapp = request.user.profile.telephone

                parent_instance.save()

            else:

                parent_form.save()



            enfant = enfant_form.save(commit=False)

            enfant.parent = parent_instance

            enfant.save()

            return redirect("parent_dashboard")

    else:

        initial_parent = {"nom": request.user.first_name}

        if request.user.last_name:

            initial_parent["nom"] = f"{request.user.first_name} {request.user.last_name}"

        parent_form = ParentForm(instance=parent_instance, initial=initial_parent)

        enfant_form = EnfantForm()



    return render(

        request,

        "core/parent_create_profile.html",

        {"parent_form": parent_form, "enfant_form": enfant_form},

    )





@login_required

def parent_dashboard(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_PARENT:

        return redirect("home")



    try:

        parent = request.user.parent

    except Parent.DoesNotExist:

        return redirect("parent_create_profile")



    has_child_form_errors = False
    if request.method == "POST":
        enfant_form = EnfantForm(request.POST)
        if enfant_form.is_valid():
            enfant = enfant_form.save(commit=False)
            enfant.parent = parent
            enfant.save()
            from django.urls import reverse
            return redirect(f"{reverse('parent_dashboard')}?enfant_id={enfant.id}")
        else:
            has_child_form_errors = True
    else:
        enfant_form = EnfantForm()



    enfants = parent.enfants.all()



    # 1. Sélection de l'enfant actif (par URL, sinon le 1er par défaut)

    enfant_id = request.GET.get("enfant_id")

    active_enfant = enfants.filter(id=enfant_id).first() if enfant_id else enfants.first()



    # 2. Recommandations dynamiques basées sur l'enfant actif et le parent
    from django.db.models import Q, Case, When, Value, IntegerField
    recommandations = TeacherProfile.objects.filter(statut_de_validation=ValidationStatus.VALIDE).select_related('user')
    
    q_matieres = Q()
    if active_enfant and active_enfant.matieres:
        for mat in active_enfant.matieres:
            q_matieres |= Q(matiere_enseignee__icontains=mat)

    q_classe_expert = Q()
    q_classe_enseignee = Q()
    if active_enfant and active_enfant.classe:
        q_classe_expert = Q(classes_expertise__icontains=active_enfant.classe)
        q_classe_enseignee = Q(classes_enseignees__icontains=active_enfant.classe)

    q_quartier = Q()
    if parent.quartier_ville_id:
        try:
            q_id = int(parent.quartier_ville_id)
            prof_ids_in_quartier = TeacherProfile.quartiers_couverts.through.objects.filter(
                quartier_id=q_id
            ).values_list('teacherprofile_id', flat=True)
            q_quartier = Q(id__in=prof_ids_in_quartier)
        except (ValueError, TypeError):
            # Fallback if string 'Cotonou' is stored somehow
            pass

    # Pour éviter l'erreur "An empty Q() can't be used as a When() condition", on les remplace par une condition toujours fausse si elles sont vides.
    valid_q_matieres = q_matieres if q_matieres else Q(pk__isnull=True)
    valid_q_classe_expert = q_classe_expert if q_classe_expert else Q(pk__isnull=True)
    valid_q_classe_enseignee = q_classe_enseignee if q_classe_enseignee else Q(pk__isnull=True)
    valid_q_quartier = q_quartier if q_quartier else Q(pk__isnull=True)

    score_annotation = (
        Case(When(valid_q_matieres, then=Value(100)), default=Value(0), output_field=IntegerField()) +
        Case(When(valid_q_classe_expert, then=Value(15)), When(valid_q_classe_enseignee, then=Value(5)), default=Value(0), output_field=IntegerField()) +
        Case(When(valid_q_quartier, then=Value(2)), default=Value(0), output_field=IntegerField()) +
        Case(When(formation_suivi_terminee=True, then=Value(20)), default=Value(0), output_field=IntegerField())
    )

    # Appliquer l'annotation et trier par score décroissant

    # puis badge formation suivi et complétion comme critères secondaires

    recommandations_annotees = recommandations.annotate(

        match_score=score_annotation

    ).filter(match_score__gt=0).order_by("-match_score", "-formation_suivi_terminee", "-profil_complet", "?")[:8]

    

    # Appliquer les ratings avant la conversion en liste (car .annotate n'existe que sur QuerySet)

    recommandations_annotees = annotate_teachers_with_ratings(recommandations_annotees)

    recommandations_list = list(recommandations_annotees)

    

    # Compléter avec d'autres profs si insuffisant

    if len(recommandations_list) < 8:

        fallback = recommandations.exclude(id__in=[r.id for r in recommandations_list]).order_by("?")[:8 - len(recommandations_list)]

        # Appliquer les ratings aussi sur le fallback

        fallback = annotate_teachers_with_ratings(fallback)

        recommandations_list.extend(list(fallback))

        

    recommandations = recommandations_list



    # 3. Engagements : On prend TOUS les engagements du parent pour être sûr de ne rien rater

    # (Même si certains n'ont pas été correctement liés à un enfant lors de la création)

    engagements_base_all = request.user.engagements_client.select_related(
        'professeur', 'professeur__user'
    ).prefetch_related(
        'enfants_concernes', 'conversation', 'professeur__parents_favoris'
    )
    
    engagements_base = engagements_base_all.filter(masque_par_parent=False)
    engagements_base_masques = engagements_base_all.filter(masque_par_parent=True)
    
    from django.db.models import Q
    engagements = engagements_base.filter(
        Q(enfants_concernes=active_enfant) | Q(enfants_concernes__isnull=True)
    ).distinct().order_by("-date_creation")
    
    engagements_masques_qs = engagements_base_masques.filter(
        Q(enfants_concernes=active_enfant) | Q(enfants_concernes__isnull=True)
    ).distinct().order_by("-date_creation")
    
    engagements_tous = list(engagements)
    for eng in engagements_tous:
        eng.check_and_update_essai_status()
        if eng.statut_general in [StatutGeneral.CONFIRME, StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE] and not eng.conversation_id:
            eng.conversation = get_or_create_engagement_conversation(eng)
        
    engagements_masques_list = list(engagements_masques_qs)
    for eng in engagements_masques_list:
        eng.check_and_update_essai_status()
        if eng.statut_general in [StatutGeneral.CONFIRME, StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE] and not eng.conversation_id:
            eng.conversation = get_or_create_engagement_conversation(eng)

    engs_essais_programmes = [e for e in engagements_tous if e.statut_general == StatutGeneral.ESSAI_PROGRAMME]
    engs_essais_confirmes = [e for e in engagements_tous if e.statut_general in [StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]]
    engs_finalises = [e for e in engagements_tous if e.statut_general == StatutGeneral.FINALISE]
    engs_termines = [e for e in engagements_tous if e.statut_general == StatutGeneral.TERMINE]



    # 4. Données additionnelles

    favoris = request.user.professeurs_favoris.select_related('user').all()

    abonnement = getattr(parent, "abonnement", None)

    # Annotation des ratings + badge Suivi Rigoureux, puis tri : certifiés, badge, note

    favoris = annotate_teachers_with_ratings(favoris).order_by(

        '-est_certifie', '-suivi_rigoureux', '-profil_complet', '-moyenne_avis'

    )



    # Annonce (Parents/Apprenants)

    announcement = ProfessorAnnouncement.objects.filter(is_active=True, target_audience__in=['PARENT_APPRENANT', 'ALL']).order_by('-created_at').first()

    active_engagement = next((e for e in engagements_tous if e.statut_general not in [StatutGeneral.ANNULE, StatutGeneral.REFUSE]), None)
    if not active_engagement and engagements_tous:
        active_engagement = engagements_tous[0]

    context = {

        "parent_details": parent,

        "enfants": enfants,

        "active_enfant": active_enfant,

        "recommandations": recommandations,

        "engagements_essais_programmes": engs_essais_programmes,

        "engagements_essais_confirmes": engs_essais_confirmes,

        "engagements_finalises": engs_finalises,

        "engagements_termines": engs_termines,
        "engagements_masques": engagements_masques_list,

        "engagements_tous": engagements_tous,
        
        "active_engagement": active_engagement,

        "abonnement": abonnement,

        "favoris": favoris,

        "enfant_form": enfant_form,

        "has_child_form_errors": has_child_form_errors,

        "show_welcome_popup": False,

        "show_visite_guidee": not request.user.profile.a_vu_visite_guidee,

        "badge_essais_programmes": len(engs_essais_programmes),

        "badge_essais_confirmes": len(engs_essais_confirmes),

    }

    

    if announcement and not announcement.dismissed_by.filter(id=request.user.id).exists():

        context['announcement'] = announcement



    return render(request, "core/parent_dashboard.html", context)









@login_required

def apprenant_create_profile(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_APPRENANT:

        return redirect("home")



    apprenant_instance = getattr(request.user, "apprenant", None)



    if request.method == "POST":

        form = ApprenantCreateProfileForm(request.POST, request.FILES, instance=apprenant_instance)

        if form.is_valid():

            apprenant = form.save(commit=False)

            apprenant.user = request.user

            apprenant.telephone = request.user.profile.telephone

            apprenant.nom = apprenant.nom or request.user.first_name

            

            apprenant.save()

            form.save_m2m()

            

            from django.urls import reverse

            if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.headers.get('Accept') == 'application/json':

                return JsonResponse({"success": True, "redirect_url": reverse("apprenant_dashboard")})

            

            return redirect("apprenant_dashboard")

        else:

            if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.headers.get('Accept') == 'application/json':

                return JsonResponse({"success": False, "errors": form.errors}, status=400)

    else:

        initial = {"nom": request.user.first_name}

        form = ApprenantCreateProfileForm(instance=apprenant_instance, initial=initial)



    return render(request, "core/apprenant_create_profile.html", {

        "form": form,

        "is_edit": apprenant_instance is not None

    })





@login_required

def apprenant_dashboard(request):

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_APPRENANT:

        return redirect("home")



    try:

        apprenant = request.user.apprenant

    except Apprenant.DoesNotExist:

        return redirect("apprenant_create_profile")



    from .choices import ValidationStatus, StatutGeneral, EngagementType, ObjectifMotivation, CreneauDisponibilite, ClassLevel



    # 1. Recommandations dynamiques basées sur la classe, matières et localisation de l'apprenant
    from django.db.models import Q, Case, When, Value, IntegerField
    base_recommandations = TeacherProfile.objects.filter(statut_de_validation=ValidationStatus.VALIDE).select_related('user')
    
    q_matieres = Q()
    if apprenant.matieres_recherchees:
        for mat in apprenant.matieres_recherchees:
            q_matieres |= Q(matiere_enseignee__icontains=mat)

    q_classe_expert = Q()
    q_classe_enseignee = Q()
    if apprenant.classe:
        q_classe_expert = Q(classes_expertise__icontains=apprenant.classe)
        q_classe_enseignee = Q(classes_enseignees__icontains=apprenant.classe)

    q_quartier = Q()
    if apprenant.quartier_ville_id:
        try:
            q_id = int(apprenant.quartier_ville_id)
            prof_ids_in_quartier = TeacherProfile.quartiers_couverts.through.objects.filter(
                quartier_id=q_id
            ).values_list('teacherprofile_id', flat=True)
            q_quartier = Q(id__in=prof_ids_in_quartier)
        except (ValueError, TypeError):
            pass

    score_annotation = (
        Case(When(q_matieres, then=Value(3)), default=Value(0), output_field=IntegerField()) +
        Case(When(q_classe_expert, then=Value(5)), When(q_classe_enseignee, then=Value(2)), default=Value(0), output_field=IntegerField()) +
        Case(When(q_quartier, then=Value(1)), default=Value(0), output_field=IntegerField()) +
        Case(When(formation_suivi_terminee=True, then=Value(2)), default=Value(0), output_field=IntegerField())
    )

    # Appliquer le score et limiter aux 8 meilleurs résultats

    recommandations_annotees = base_recommandations.annotate(

        reco_score=score_annotation

    ).filter(reco_score__gt=0).order_by("-reco_score", "-formation_suivi_terminee", "-profil_complet", "?")[:8]

    

    # Appliquer les ratings avant la conversion en liste (car .annotate n'existe que sur QuerySet)

    recommandations_annotees = annotate_teachers_with_ratings(recommandations_annotees)

    recommandations_list = list(recommandations_annotees)

    

    # Compléter avec d'autres profs si insuffisant

    if len(recommandations_list) < 8:

        fallback = base_recommandations.exclude(

            id__in=[r.id for r in recommandations_list]

        ).order_by("?")[:8 - len(recommandations_list)]

        # Appliquer les ratings aussi sur le fallback

        fallback = annotate_teachers_with_ratings(fallback)

        recommandations_list.extend(list(fallback))

        

    recommandations = recommandations_list



    # 2. Engagements filtrés pour l'apprenant (parent_apprenant=request.user)

    engagements = request.user.engagements_client.select_related(

        'professeur', 'professeur__user'

    ).prefetch_related(

        'enfants_concernes', 'conversation', 'professeur__parents_favoris'

    ).order_by("-date_creation")

    engagements_tous = list(engagements)
    for eng in engagements_tous:
        eng.check_and_update_essai_status()
        if eng.statut_general in [StatutGeneral.CONFIRME, StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE] and not eng.conversation_id:
            eng.conversation = get_or_create_engagement_conversation(eng)



    engs_essais_programmes = [e for e in engagements_tous if e.statut_general == StatutGeneral.ESSAI_PROGRAMME]

    engs_essais_confirmes = [e for e in engagements_tous if e.statut_general in [StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]]

    engs_finalises = [e for e in engagements_tous if e.statut_general == StatutGeneral.FINALISE]

    engs_termines = [e for e in engagements_tous if e.statut_general == StatutGeneral.TERMINE]



    # 3. Abonnement & Favoris

    abonnement = request.user.abonnements.first()

    favoris = TeacherProfile.objects.select_related('user').filter(parents_favoris=request.user)



    # Annotation des ratings + badge Suivi Rigoureux, puis tri : certifiés, badge, note

    favoris = annotate_teachers_with_ratings(favoris).order_by(

        '-est_certifie', '-suivi_rigoureux', '-profil_complet', '-moyenne_avis'

    )



    engagements_masques_list = [] # Temporaire si on veut gérer les masqués pour apprenants plus tard
    
    active_engagement = next((e for e in engagements_tous if e.statut_general not in [StatutGeneral.ANNULE, StatutGeneral.REFUSE]), None)
    if not active_engagement and engagements_tous:
        active_engagement = engagements_tous[0]

    context = {

        "apprenant": apprenant,

        "recommandations": recommandations,

        "engagements_essais_programmes": engs_essais_programmes,

        "engagements_essais_confirmes": engs_essais_confirmes,

        "engagements_finalises": engs_finalises,

        "engagements_termines": engs_termines,
        "engagements_masques": engagements_masques_list,

        "engagements_tous": engagements_tous,
        
        "active_engagement": active_engagement,

        "abonnement": abonnement,

        "favoris": favoris,

        "show_welcome_popup": False,

        "show_visite_guidee": not request.user.profile.a_vu_visite_guidee,

        "badge_essais_programmes": len(engs_essais_programmes),

        "badge_essais_confirmes": len(engs_essais_confirmes),

    }



    # Annonce (Parents/Apprenants)

    announcement = ProfessorAnnouncement.objects.filter(is_active=True, target_audience__in=['PARENT_APPRENANT', 'ALL']).order_by('-created_at').first()

    if announcement and not announcement.dismissed_by.filter(id=request.user.id).exists():

        context['announcement'] = announcement



    return render(request, "core/apprenant_dashboard.html", context)





@login_required
def gestion_plan(request):
    from .models import Profile, Engagement, Abonnement
    from .choices import StatutGeneral, TypeAbonnement

    # Sécurité Rôle
    try:
        user_profile = request.user.profile
    except Profile.DoesNotExist:
        return redirect("finalisation_compte")

    engagement_a_finaliser = Engagement.objects.filter(
        parent_apprenant=request.user,
        statut_general__in=[StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]
    ).order_by('-date_creation').first()

    current_plan = user_profile.current_plan
    is_access_plus = (current_plan == TypeAbonnement.ACCESS_PREMIUM)
    latest_abonnement = request.user.abonnements.order_by('-id').first()

    context = {
        'user_profile': user_profile,
        'current_plan': current_plan,
        'is_access_plus': is_access_plus,
        'latest_abonnement': latest_abonnement,
        'engagement_a_finaliser': engagement_a_finaliser,
    }

    return render(request, "core/gestion_plan.html", context)


@login_required
def explication_access_plus(request):
    from .models import Profile, Engagement
    from .choices import StatutGeneral

    try:
        user_profile = request.user.profile
    except Profile.DoesNotExist:
        return redirect("finalisation_compte")

    engagement_a_finaliser = Engagement.objects.filter(
        parent_apprenant=request.user,
        statut_general__in=[StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]
    ).order_by('-date_creation').first()

    context = {
        'user_profile': user_profile,
        'engagement_a_finaliser': engagement_a_finaliser,
    }

    return render(request, "core/explication_access_plus.html", context)





@login_required

@require_http_methods(["POST"])

def downgrade_to_standard(request):

    from django.utils import timezone

    from .models import Abonnement, TypeAbonnement

    

    # Créer un abonnement standard à partir d'aujourd'hui

    Abonnement.objects.create(

        user=request.user,

        type_abonnement=TypeAbonnement.STANDARD,

        date_debut=timezone.now().date()

    )

    # L'historique des engagements payants ou non sera géré par la logique existante 

    # de verrouillage (is_blocked) qui s'appuie sur le plan en cours.

    return redirect('gestion_plan')







# Vues pour le système de recherche et profils hybride

def track_teacher_view(request, teacher_profile):

    from django.utils import timezone

    from datetime import timedelta

    from .models import VueProfil, Profile

    

    # Nettoyage paresseux des anciennes vues (vieux de plus de 60 jours)

    limit_date = timezone.now() - timedelta(days=60)

    VueProfil.objects.filter(professeur_vise=teacher_profile, date_consultation__lt=limit_date).delete()



    if not request.user.is_authenticated:

        session_key = f'viewed_prof_{teacher_profile.id}_{timezone.now().date()}'

        if not request.session.get(session_key):

            request.session[session_key] = True

            return True

        return False

        

    try:

        # Ne pas compter si le visiteur est un prof

        if request.user.profile.role == Profile.ROLE_PROF:

            return False

    except Profile.DoesNotExist:

        pass

        

    # Ne pas compter si c'est le professeur lui-même

    if request.user.id == teacher_profile.user.id:

        return False

        

    # Ne pas compter pour les comptes de test

    if getattr(settings, 'TEST_ACCOUNT_EMAILS', []) and request.user.email in settings.TEST_ACCOUNT_EMAILS:

        return False

        

    start_of_day = timezone.now().replace(hour=0, minute=0, second=0, microsecond=0)

    

    vue_exists = VueProfil.objects.filter(

        professeur_vise=teacher_profile,

        visiteur_utilisateur=request.user,

        date_consultation__gte=start_of_day

    ).exists()

    

    is_new_view = False

    if not vue_exists:

        VueProfil.objects.create(

            professeur_vise=teacher_profile,

            visiteur_utilisateur=request.user

        )

        is_new_view = True

        # Recalcul de nb_vues_total basé sur les vues conservées (max 60 jours)

        teacher_profile.nb_vues_total = VueProfil.objects.filter(professeur_vise=teacher_profile).count()

        

        # Calcul des vues du mois (pour info, depuis le début du mois)

        first_day_of_month = timezone.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        teacher_profile.nb_vues_mois = VueProfil.objects.filter(

            professeur_vise=teacher_profile, 

            date_consultation__gte=first_day_of_month

        ).count()

        

        teacher_profile.save(update_fields=['nb_vues_total', 'nb_vues_mois'])

        

    return is_new_view



def seo_directory_page(request, subject_slug, city_slug):

    """Page de répertoire dynamique (SEO Programmatique)

    

    Optimisations appliquées :

    - select_related('user') pour la FK directe

    - prefetch_related('parents_favoris') pour le M2M utilisé dans _teacher_card.html

    - annotate_teachers_with_ratings() pour avis/badges en une seule requête SQL

    - Paginator Django natif (12 profs/page) pour limiter le DOM

    - Agrégation Avg sur le queryset filtré, pas sur la page paginée

    """

    from django.utils.text import slugify

    from django.db.models import Avg

    from django.http import Http404

    from django.core.paginator import Paginator

    from .choices import Matiere, Localisation, ValidationStatus, ClassLevel

    import random

    

    # ── 1. Reverse mapping (slug → nom réel) ──

    subject_name = None

    city_name = None

    

    for mat in Matiere.LISTE:

        if slugify(mat) == subject_slug:

            subject_name = mat

            break

            

    from .models import Quartier
    villes = Quartier.objects.exclude(ville='').values_list('ville', flat=True).distinct()
    for v in villes:
        if slugify(v) == city_slug:
            city_name = v
            break

    if not city_name:
        raise Http404("Ville non reconnue")
    if not subject_name:
        raise Http404("Matière non reconnue")

    # ── 2. Queryset optimisé (Anti N+1) ──
    queryset = (
        TeacherProfile.objects
        .select_related('user')                 # FK directe → 1 JOIN
        .prefetch_related('parents_favoris')     # M2M favoris → 1 requête séparée
        .filter(statut_de_validation=ValidationStatus.VALIDE)
        .filter(quartiers_couverts__ville__iexact=city_name)
        .filter(matiere_enseignee__icontains=subject_name)
        .distinct()
    )

    

    # ── 2.5 Filtrage Additionnel sur place ──

    classe_filter = request.GET.get('classe', '').strip()

    prix_filter = request.GET.get('prix', '').strip()



    if classe_filter:

        from django.db.models import Q, Case, When, Value, BooleanField

        queryset = queryset.filter(

            Q(classes_expertise__icontains=classe_filter) | Q(classes_enseignees__icontains=classe_filter)

        ).annotate(

            is_expert_classe=Case(

                When(classes_expertise__icontains=classe_filter, then=Value(True)),

                default=Value(False),

                output_field=BooleanField()

            )

        )

        

    if prix_filter:

        from django.conf import settings

        thresholds = [int(t) for t in settings.PRICE_THRESHOLDS]

        if prix_filter == f"0-{thresholds[0]}":

            queryset = queryset.filter(tarif_horaire__lt=thresholds[0])

        elif prix_filter == f"{thresholds[0]}-{thresholds[1]}":

            queryset = queryset.filter(tarif_horaire__gte=thresholds[0], tarif_horaire__lte=thresholds[1])

        elif prix_filter == f"{thresholds[1]}-{thresholds[2]}":

            queryset = queryset.filter(tarif_horaire__gte=thresholds[1], tarif_horaire__lte=thresholds[2])

        elif prix_filter == f"{thresholds[2]}+":

            queryset = queryset.filter(tarif_horaire__gt=thresholds[2])



    teachers_qs = queryset

    

    fallback_active = False

    if not teachers_qs.exists() and not classe_filter and not prix_filter:

        teachers_qs = TeacherProfile.objects.select_related('user').filter(
            statut_de_validation=ValidationStatus.VALIDE, quartiers_couverts__ville__iexact=city_name
        ).distinct()

        fallback_active = True

    

    # Annotations (avis, badges) — une seule passe SQL

    teachers_qs = annotate_teachers_with_ratings(teachers_qs)

    

    # Tri : badge formation suivi d'abord, puis score fiabilité, puis meilleure note, puis récent

    teachers_qs = teachers_qs.order_by('-formation_suivi_terminee', '-score_fiabilite', '-moyenne_avis', '-id')

    

    # Comptage et tarif moyen sur le queryset COMPLET (avant pagination)

    teacher_count = teachers_qs.count()

    avg_price_aggr = teachers_qs.aggregate(Avg('tarif_horaire'))

    average_price = avg_price_aggr['tarif_horaire__avg']

    average_price = int(average_price) if average_price else 2500

    

    # ── 3. Pagination (12 cartes/page pour mobile léger) ──

    paginator = Paginator(teachers_qs, 12)

    page_number = request.GET.get('page', 1)

    teachers_page = paginator.get_page(page_number)

    

    available_classes = ClassLevel.get_choices()

    

    # ── 4. FAQ dynamique ──

    faq_items = [

        {

            "question": f"Comment fonctionne la sélection des professeurs de {subject_name} à {city_name} ?",

            "answer": f"Chaque profil indépendant inscrit sur Prof Chez Vous passe un processus de validation strict. Un enseignant ne peut proposer ses services dans une discipline que s'il a fourni des preuves concrètes et vérifiées de ses compétences pour cette matière spécifique."

        },

        {

            "question": f"Quel est le tarif d'un accompagnement personnalisé sur cette page ?",

            "answer": f"Le tarif moyen constaté pour les cours de {subject_name} dans la zone de {city_name} s'élève à {average_price} FCFA par heure. Les enseignants fixent leurs tarifs de manière indépendante, notamment en fonction de la classe de l'apprenant (de la 6ème à la Terminale)."

        },

        {

            "question": f"Comment s'assurer du suivi des cours ?",

            "answer": "La plateforme met à disposition des outils pour tracer l'évolution pédagogique. L'enseignant établit un score de maîtrise initial lors du premier contact et consigne un journal de session après chaque intervention pour documenter le travail effectué."

        }

    ]

    

    # ── 5. Maillage interne ──

    all_cities = [v for v in villes if slugify(v) != city_slug]

    random.shuffle(all_cities)

    neighboring_cities = [{"name": c, "slug": slugify(c)} for c in all_cities[:4]]

    

    all_subj = [m for m in Matiere.LISTE if slugify(m) != subject_slug]

    random.shuffle(all_subj)

    other_subjects = [{"name": s, "slug": slugify(s)} for s in all_subj[:4]]



    context = {

        "subject": {"name": subject_name, "slug": subject_slug},

        "city": {"name": city_name, "slug": city_slug},

        "teacher_count": teacher_count,

        "average_price": average_price,

        "teachers_list": teachers_page,       # Page paginée, pas le queryset brut

        "available_classes": available_classes,

        "faq_items": faq_items,

        "neighboring_cities": neighboring_cities,

        "other_subjects": other_subjects,

        "fallback_active": fallback_active,

        "current_classe": classe_filter,

        "current_prix": prix_filter,

    }

    

    return render(request, "core/seo_directory.html", context)



def professeur_detail(request, teacher_slug):

    """Page profil professeur dynamique pour SEO avec robustesse accrue"""

    from .choices import CourseMode, ClassLevel

    teacher = get_object_or_404(TeacherProfile.objects.select_related('user').prefetch_related('evaluations_recues', 'diplomes'), slug=teacher_slug)

    

    is_new_view = track_teacher_view(request, teacher)

    

    if is_new_view:

        # Statistiques de lancement

        teacher.nb_vues_profil += 1

        teacher.save(update_fields=['nb_vues_profil'])

    

    # Calcul des stats sécurisé

    from django.db.models import Avg, Count

    from .choices import EngagementType

    engs_stats = teacher.engagements.filter(type_engagement=EngagementType.ESSAI).exclude(temps_reponse_prof__isnull=True)

    temps_moyen_reponse = engs_stats.aggregate(avg=Avg('temps_reponse_prof'))['avg'] if engs_stats.exists() else None

    

    engagements_actifs = teacher.engagements.filter(

        statut_general__in=[StatutGeneral.EN_COURS, StatutGeneral.CONFIRME, StatutGeneral.FINALISE]

    ).count()



    # Moyenne avis dynamique

    evals_stats = teacher.evaluations_recues.aggregate(

        real_note=Avg('note'),

        real_count=Count('id')

    )

    if evals_stats['real_count'] > 0:

        teacher.moyenne_avis = round(evals_stats['real_note'], 1)

        teacher.nombre_avis = evals_stats['real_count']

    else:

        teacher.moyenne_avis = teacher.note_initiale_equipe

        teacher.nombre_avis = 1



    # Badge "Suivi Rigoureux" "” calculé sur l'instance unique (même règle que l'annotation SQL)

    from django.utils import timezone as tz

    _date_limite = tz.now() - tz.timedelta(days=settings.SUIVI_RIGOUREUX_JOURS_RECENCE)

    _nb_bilans = teacher.engagements.filter(

        seances__objectifs__gt=''

    ).aggregate(total=Count('seances', distinct=True))['total'] or 0

    _nb_actifs = teacher.engagements.filter(statut_general=StatutGeneral.FINALISE).count()



    if _nb_bilans < settings.SUIVI_RIGOUREUX_SEUIL_BILANS:

        # Seuil non atteint â†’ pas de badge

        teacher.suivi_rigoureux = False

    elif _nb_actifs == 0:

        # Bon passif, pas d'engagement actif â†’ badge conservé

        teacher.suivi_rigoureux = True

    else:

        # Engagement actif : vérifier la récence du dernier bilan

        from django.db.models import Max as _Max

        _last_bilan = teacher.engagements.filter(

            seances__objectifs__gt=''

        ).aggregate(last=_Max('seances__creee_le'))['last']

        teacher.suivi_rigoureux = (_last_bilan is not None and _last_bilan >= _date_limite)

    

    # Auth context

    is_parent = False

    is_premium = False

    can_schedule_trial = True

    parent_children = []

    parent_children_json = "[]"

    existing_engagement = None

    existing_engagement_json = "null"

    existing_conversation_id = None

    

    if request.user.is_authenticated:

        # is_premium est vrai si l'utilisateur a un abonnement actif ACCESS_PREMIUM

        if hasattr(request.user, 'profile') and request.user.profile.current_plan == TypeAbonnement.ACCESS_PREMIUM:

            is_premium = True

        if hasattr(request.user, 'profile'):
            can_schedule_trial = True



        # Vérifier conversation existante

        from .models import Conversation

        conv = Conversation.objects.filter(participants=request.user).filter(participants=teacher.user).first()

        if conv:

            existing_conversation_id = conv.id



        if hasattr(request.user, 'profile') and request.user.profile.role == Profile.ROLE_PARENT:

            is_parent = True

            if hasattr(request.user, 'parent'):

                parent_children = list(request.user.parent.enfants.all().values('id', 'prenom'))

                parent_children_json = json.dumps(parent_children)

                

        # Vérifier engagement existant (priorité à l'attente pour modification)

        existing_engagement_obj = teacher.engagements.filter(

            parent_apprenant=request.user,

            statut_general__in=[StatutGeneral.EN_ATTENTE, StatutGeneral.ESSAI_PROGRAMME]

        ).first()

        

        if not existing_engagement_obj:

            # Sinon vérifier s'il y a un engagement actif

            existing_engagement_obj = teacher.engagements.filter(

                parent_apprenant=request.user,

                statut_general__in=[StatutGeneral.CONFIRME, StatutGeneral.EN_COURS, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]

            ).first()



        if existing_engagement_obj:

            existing_engagement = existing_engagement_obj

            existing_engagement_json = json.dumps({

                'id': existing_engagement_obj.id,

                'matiere': existing_engagement_obj.matiere,

                'mode_de_cours': existing_engagement_obj.mode_de_cours,

                'frequence': existing_engagement_obj.frequence_hebdomadaire,

                'duree': existing_engagement_obj.duree_seance,

                'status': existing_engagement_obj.statut_general,

                'type': 'essai' if existing_engagement_obj.type_engagement == EngagementType.ESSAI else 'standard',

                'enfant_id': existing_engagement_obj.enfants_concernes.first().id if hasattr(existing_engagement_obj, 'enfants_concernes') and existing_engagement_obj.enfants_concernes.exists() else (existing_engagement_obj.enfants_concernes.id if hasattr(existing_engagement_obj.enfants_concernes, 'id') else None),

                'classe': existing_engagement_obj.classe,

                'localisation': existing_engagement_obj.localisation_option,

                'date_debut': existing_engagement_obj.date_debut.strftime('%Y-%m-%d') if existing_engagement_obj.date_debut else None,

                'budget': str(existing_engagement_obj.budget_convenu) if existing_engagement_obj.budget_convenu else None,

                'duree_mois': existing_engagement_obj.duree_mois,

                'date_essai': timezone.localtime(existing_engagement_obj.date_heure_essai).strftime('%Y-%m-%dT%H:%M') if existing_engagement_obj.date_heure_essai else None,

                'description_essai': existing_engagement_obj.description_essai,

                'indications_geographiques': existing_engagement_obj.indications_geographiques,

                'plateforme_visio': existing_engagement_obj.plateforme_visio_preferee,

                'lien_cours_essai': existing_engagement_obj.lien_cours_essai,

            })



    # Conversion des codes en noms lisibles

    mode_map = dict(CourseMode.CHOICES)

    class_map = dict(ClassLevel.CHOICES)

    readable_expertise = [class_map.get(c, c) for c in getattr(teacher, 'classes_expertise', [])]

    readable_classes = [class_map.get(c, c) for c in getattr(teacher, 'classes_enseignees', [])]

    readable_modes = [mode_map.get(m, m) for m in getattr(teacher, 'modes_de_cours', [])]

        

    # --- Open Graph : calcul serveur de l'URL image pour Facebook/WhatsApp/LinkedIn ---
    # On utilise le SDK Cloudinary pour générer l'URL avec transformations,
    # ce qui est plus fiable que la manipulation regex côté template.
    og_image_width = 1200
    og_image_height = 630
    og_image_url = None

    if teacher.photo_de_profil:
        try:
            raw_url = teacher.photo_de_profil.url
            if raw_url and 'res.cloudinary.com' in str(raw_url):
                try:
                    import cloudinary.utils
                    import re
                    import os
                    
                    # Extraire le public_id directement de l'URL existante ou du nom
                    raw_str = str(raw_url)
                    parts = raw_str.split('/upload/')
                    if len(parts) == 2:
                        path = parts[1]
                        path = re.sub(r'^v\d+/', '', path)
                        public_id = os.path.splitext(path)[0]
                    else:
                        public_id = os.path.splitext(teacher.photo_de_profil.name)[0]
                        if not public_id.startswith('media/'):
                            public_id = f"media/{public_id}"
                    
                    # CORRECTIF MAJEUR : Si la base de données a perdu le dossier parent, on le force
                    # (Cloudinary stocke bien dans teachers/profile_photos/ mais la DB renvoie parfois media/IMG_...)
                    if 'teachers/profile_photos/' not in public_id:
                        public_id = public_id.replace('media/', 'media/teachers/profile_photos/')
                    
                    og_image_url, _ = cloudinary.utils.cloudinary_url(
                        public_id,
                        width=og_image_width,
                        height=og_image_height,
                        crop="fill",
                        gravity="face",
                        format="jpg",
                        quality="auto",
                        secure=True
                    )
                except Exception:
                    # Fallback : utiliser l'URL brute avec injection de transformation
                    from core.templatetags.image_utils import cloudinary_og
                    og_image_url = cloudinary_og(raw_url)
            elif raw_url:
                # Image locale (pas Cloudinary)
                og_image_url = request.build_absolute_uri(raw_url)
                og_image_width = 800
                og_image_height = 1000
        except Exception:
            og_image_url = None

    if not og_image_url:
        from django.templatetags.static import static
        og_image_url = request.build_absolute_uri(static('core/images/logo_pr.jpg'))
        og_image_width = 500
        og_image_height = 500

    context = {

        'teacher': teacher,

        'teacher_slug': teacher_slug,

        'user': request.user,

        'temps_moyen_reponse': temps_moyen_reponse,

        'engagements_actifs': engagements_actifs,

        'is_parent': is_parent,

        'is_premium': is_premium,

        'can_schedule_trial': can_schedule_trial,

        'readable_modes': readable_modes,

        'readable_expertise': readable_expertise,

        'readable_classes': readable_classes,

        'parent_children': parent_children,

        'parent_children_json': parent_children_json,

        'existing_engagement': existing_engagement,

        'existing_engagement_json': existing_engagement_json,

        'existing_conversation_id': existing_conversation_id,

        'days_list': ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"],

        'og_image_url': og_image_url,

        'og_image_width': og_image_width,

        'og_image_height': og_image_height,

    }



    # --- SEO: Professeurs Similaires ---

    related_teachers = TeacherProfile.objects.filter(

        statut_de_validation=ValidationStatus.VALIDE

    ).exclude(id=teacher.id)



    # Priorité 1: Même matière (plus flexible avec icontains)

    same_matiere = related_teachers.filter(matiere_enseignee__icontains=teacher.matiere_enseignee)

    if same_matiere.count() >= 4:

        related_teachers = same_matiere.order_by('?')[:4]

    else:

        # Priorité 2: Même ville/quartier

        same_loc = related_teachers.filter(quartiers_couverts__in=teacher.quartiers_couverts.all())

        related_teachers = (same_matiere | same_loc).distinct().order_by('?')[:4]



    context['related_teachers'] = annotate_teachers_with_ratings(related_teachers)

    

    return render(request, "core/professeur_detail.html", context)





@require_http_methods(["GET"])

def api_teacher_profile(request, teacher_slug):

    """API pour récupérer les données du professeur (pour le side panel) avec gestion d'erreur robuste"""

    try:

        from .choices import CourseMode, ClassLevel

        teacher = TeacherProfile.objects.select_related('user').prefetch_related(
            'videos',
            'quartiers_couverts',
            'diplomes',
            'engagements'
        ).get(slug=teacher_slug)

        is_new_view = track_teacher_view(request, teacher)
        if is_new_view:
            teacher.nb_vues_profil += 1
            teacher.save(update_fields=['nb_vues_profil'])

        # Calcul des stats sécurisé
        from django.db.models import Avg, Count

        engs_stats = teacher.engagements.exclude(temps_reponse_prof__isnull=True)
        temps_moyen_reponse = engs_stats.aggregate(avg=Avg('temps_reponse_prof'))['avg'] if engs_stats.exists() else None

        engagements_actifs = teacher.engagements.filter(
            statut_general__in=[StatutGeneral.EN_COURS, StatutGeneral.CONFIRME, StatutGeneral.FINALISE]
        ).count()

        # Professeurs similaires pour le Side Panel (optimisé sans order_by('?'))
        related_teachers = TeacherProfile.objects.filter(
            statut_de_validation=ValidationStatus.VALIDE
        ).exclude(id=teacher.id).select_related('user').prefetch_related('quartiers_couverts')

        same_matiere = related_teachers.filter(matiere_enseignee__icontains=teacher.matiere_enseignee)
        if same_matiere.count() >= 4:
            related_teachers = same_matiere.order_by('-id')[:4]
        else:
            same_loc = related_teachers.filter(quartiers_couverts__in=teacher.quartiers_couverts.all())
            related_teachers = (same_matiere | same_loc).distinct().order_by('-id')[:4]

        related_teachers = annotate_teachers_with_ratings(related_teachers)

        

        # Moyenne avis dynamique

        evals_stats = teacher.evaluations_recues.aggregate(

            real_note=Avg('note'),

            real_count=Count('id')

        )

        if evals_stats['real_count'] > 0:

            teacher.moyenne_avis = round(evals_stats['real_note'], 1)

            teacher.nombre_avis = evals_stats['real_count']

        else:

            teacher.moyenne_avis = teacher.note_initiale_equipe

            teacher.nombre_avis = 1

        

        # Contexte d'authentification sécurisé

        is_parent = False

        is_premium = False

        can_schedule_trial = True

        parent_children = []

        existing_engagement = None

        existing_conversation_id = None

        existing_engagement_obj = None

        existing_engagement_dict = None

        

        if request.user.is_authenticated:

            # Vérifier conversation existante

            from .models import Conversation

            conv = Conversation.objects.filter(participants=request.user).filter(participants=teacher.user).first()

            if conv:

                existing_conversation_id = conv.id

                

            try:

                # is_premium est vrai si l'utilisateur a un abonnement actif ACCESS_PREMIUM

                if hasattr(request.user, 'profile') and request.user.profile.current_plan == TypeAbonnement.ACCESS_PREMIUM:

                    is_premium = True

                if hasattr(request.user, 'profile'):
                    can_schedule_trial = True



                if hasattr(request.user, 'profile') and request.user.profile.role == Profile.ROLE_PARENT:

                    is_parent = True

                    if hasattr(request.user, 'parent'):

                        parent_children = list(request.user.parent.enfants.all().values('id', 'prenom'))

                

                # Vérifier engagement existant (priorité à l'attente pour modification)

                existing_engagement_obj = teacher.engagements.filter(

                    parent_apprenant=request.user,

                    statut_general__in=[StatutGeneral.EN_ATTENTE, StatutGeneral.ESSAI_PROGRAMME]

                ).first()

                

                if not existing_engagement_obj:

                    # Sinon vérifier s'il y a un engagement actif

                    existing_engagement_obj = teacher.engagements.filter(

                        parent_apprenant=request.user,

                        statut_general__in=[StatutGeneral.CONFIRME, StatutGeneral.EN_COURS, StatutGeneral.ESSAI_CONFIRME, StatutGeneral.ESSAI_REALISE]

                    ).first()



                existing_engagement_dict = None

                if existing_engagement_obj:

                    existing_engagement_dict = {

                        'id': existing_engagement_obj.id,

                        'matiere': existing_engagement_obj.matiere,

                        'mode_de_cours': existing_engagement_obj.mode_de_cours,

                        'frequence': existing_engagement_obj.frequence_hebdomadaire,

                        'duree': existing_engagement_obj.duree_seance,

                        'status': existing_engagement_obj.statut_general,

                        'type': 'essai' if existing_engagement_obj.type_engagement == EngagementType.ESSAI else 'standard',

                        'enfant_id': existing_engagement_obj.enfants_concernes.first().id if hasattr(existing_engagement_obj, 'enfants_concernes') and hasattr(existing_engagement_obj.enfants_concernes, 'exists') and existing_engagement_obj.enfants_concernes.exists() else (existing_engagement_obj.enfants_concernes.id if hasattr(existing_engagement_obj, 'enfants_concernes') and hasattr(existing_engagement_obj.enfants_concernes, 'id') else None),

                        'classe': existing_engagement_obj.classe,

                        'localisation': existing_engagement_obj.localisation_option,

                        'date_debut': existing_engagement_obj.date_debut.strftime('%Y-%m-%d') if existing_engagement_obj.date_debut else None,

                        'budget': str(existing_engagement_obj.budget_convenu) if existing_engagement_obj.budget_convenu else None,

                        'duree_mois': existing_engagement_obj.duree_mois,

                        'date_essai': timezone.localtime(existing_engagement_obj.date_heure_essai).strftime('%Y-%m-%dT%H:%M') if existing_engagement_obj.date_heure_essai else None,

                        'description_essai': existing_engagement_obj.description_essai,

                        'indications_geographiques': existing_engagement_obj.indications_geographiques,

                        'plateforme_visio': existing_engagement_obj.plateforme_visio_preferee,

                        'lien_cours_essai': existing_engagement_obj.lien_cours_essai,

                    }

            except Exception:

                pass

        

        # Conversion des codes en noms lisibles

        mode_map = dict(CourseMode.CHOICES)

        class_map = dict(ClassLevel.CHOICES)

        readable_expertise = [class_map.get(c, c) for c in getattr(teacher, 'classes_expertise', [])]

        readable_classes = [class_map.get(c, c) for c in getattr(teacher, 'classes_enseignees', [])]

        readable_modes = [mode_map.get(m, m) for m in getattr(teacher, 'modes_de_cours', [])]

            

        html = render_to_string('core/components/teacher_profile.html', {

            'teacher': teacher,

            'user': request.user,

            'is_side_panel': True,

            'temps_moyen_reponse': temps_moyen_reponse,

            'engagements_actifs': engagements_actifs,

            'is_parent': is_parent,

            'is_premium': is_premium,

            'can_schedule_trial': can_schedule_trial,

            'existing_conversation_id': existing_conversation_id,

            'readable_modes': readable_modes,

            'readable_expertise': readable_expertise,

            'readable_classes': readable_classes,

            'related_teachers': related_teachers,

            'days_list': ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"],

            'parent_children': parent_children,

            'existing_engagement': existing_engagement_obj

        }, request=request)

        

        return JsonResponse({

            'html': html,

            'parent_children': parent_children,

            'existing_engagement': existing_engagement_dict,

            'existing_conversation_id': existing_conversation_id,

        })

        

    except TeacherProfile.DoesNotExist:

        return JsonResponse({'error': 'Professeur non trouvé'}, status=404)

    except Exception as e:

        import traceback

        print(traceback.format_exc()) # Log l'erreur complète sur Render

        return JsonResponse({'error': f"Erreur interne: {str(e)}"}, status=500)





@csrf_exempt

@require_http_methods(["POST"])

def api_engagement(request):

    """API pour créer une proposition d'engagement (Standard ou Essai)"""

    if not request.user.is_authenticated:

        return JsonResponse({'error': 'Utilisateur non authentifié'}, status=401)

    

    try:

        data = json.loads(request.body)

        teacher_id = data.get('teacher_id')

        

        if hasattr(request.user, 'teacher_profile') and str(request.user.teacher_profile.id) == str(teacher_id):

            return JsonResponse({'error': 'Un professeur ne peut pas s\'auto-engager'}, status=403)

            

        teacher = get_object_or_404(TeacherProfile, id=teacher_id)

        

        # Champs communs

        matiere = data.get('matiere', '')

        course_mode = data.get('course_mode', '')

        localisation = data.get('localisation', '')

        plateforme = data.get('plateforme_visio', '')

        

        # Créer la conversation si besoin

        # Pour faire simple on associe juste l'engagement

        

        engagement_type_str = data.get('engagement_type', 'standard')

        type_eng = EngagementType.ESSAI if engagement_type_str == 'essai' else EngagementType.NORMAL

        # Recherche d'un engagement existant non terminé

        existing = Engagement.objects.filter(

            professeur=teacher,

            parent_apprenant=request.user

        ).exclude(statut_general__in=[StatutGeneral.TERMINE, StatutGeneral.ANNULE, StatutGeneral.REFUSE, StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE]).first()


        engagement = None

        if existing:

            if existing.type_engagement == EngagementType.ESSAI and type_eng == EngagementType.NORMAL:

                from django.utils import timezone

                dt_fin = existing.date_heure_fin_essai or existing.date_heure_essai

                if dt_fin and dt_fin > timezone.now():

                    return JsonResponse({'error': "Vous avez un cours d'essai programmé avec ce professeur. Vous pourrez basculer sur un engagement standard une fois la séance complétée (date et heure passées) ou en annulant l'essai en cours."}, status=400)

                

                if existing.statut_general in [StatutGeneral.EN_ATTENTE, StatutGeneral.ESSAI_PROGRAMME]:

                    engagement = existing

                else:

                    # Allow creating a new standard engagement without raising error

                    pass

            elif existing.statut_general in [StatutGeneral.EN_ATTENTE, StatutGeneral.ESSAI_PROGRAMME]:

                engagement = existing

            else:

                return JsonResponse({'error': 'Vous avez déjà un engagement actif ou confirmé avec ce professeur.'}, status=400)



        is_new_engagement = False

        if not engagement:

            # Vérifier le quota d'essai uniquement lors d'une NOUVELLE création (pas une mise à jour)
            # La programmation d'essai est ouverte sans blocus restrictif
            engagement = Engagement(

                professeur=teacher,

                parent_apprenant=request.user,

                statut_general=StatutGeneral.ESSAI_PROGRAMME

            )

            is_new_engagement = True

            

        engagement.type_engagement = type_eng

        raw_matiere = data.get('matiere', [])
        if isinstance(raw_matiere, str):
            raw_matiere = [raw_matiere] if raw_matiere else []
        engagement.matiere = ', '.join(raw_matiere)

        engagement.classe = data.get('classe', '')

        engagement.mode_de_cours = data.get('course_mode', '')

        loc_val = str(data.get('localisation', '')).strip()
        q_obj = None
        if loc_val.isdigit():
            from .models import Quartier
            q_obj = Quartier.objects.filter(id=int(loc_val)).first()
            if q_obj:
                loc_val = f"{q_obj.nom} ({q_obj.ville})" if q_obj.ville else q_obj.nom
        engagement.localisation_option = loc_val

        is_online_mode = course_mode in ['ONLINE', 'DISTANCE']

        # Sécurité : indications géographiques uniquement pour les essais physiques (anti-contournement)
        engagement.indications_geographiques = data.get('indications_geographiques', '') if (type_eng == EngagementType.ESSAI and not is_online_mode) else ''

        if type_eng == EngagementType.ESSAI:
            if is_online_mode:
                plateforme_visio = str(data.get('plateforme_visio', '')).strip()
                lien_cours_essai = str(data.get('lien_cours_essai', '')).strip()

                if not plateforme_visio:
                    return JsonResponse({'error': "Pour un cours d'essai en visioconférence, veuillez sélectionner la plateforme de visioconférence."}, status=400)
                if not lien_cours_essai:
                    return JsonResponse({'error': "Pour un cours d'essai en visioconférence, veuillez renseigner le lien de la salle de cours en ligne."}, status=400)

                if not (lien_cours_essai.startswith('http://') or lien_cours_essai.startswith('https://')):
                    lien_cours_essai = 'https://' + lien_cours_essai

                engagement.plateforme_visio_preferee = plateforme_visio
                engagement.lien_cours_essai = lien_cours_essai
                engagement.localisation_option = ''
            else:
                # Cours à domicile ou physique
                if not loc_val:
                    return JsonResponse({'error': "Pour un cours d'essai à domicile / en présentiel, veuillez sélectionner une localisation."}, status=400)
                engagement.plateforme_visio_preferee = ''
                engagement.lien_cours_essai = ''

            from django.utils.dateparse import parse_datetime

            from django.utils.timezone import make_aware, is_naive, now

            date_essai_str = data.get('date_essai')

            if date_essai_str:

                dt = parse_datetime(date_essai_str)

                if dt and is_naive(dt): dt = make_aware(dt)

                if dt and dt <= now():

                    return JsonResponse({'error': "La date et l'heure du cours d'essai doivent être postérieures au moment présent."}, status=400)

                engagement.date_heure_essai = dt

            date_fin_essai_str = data.get('date_fin_essai')

            if date_fin_essai_str:

                dt_fin = parse_datetime(date_fin_essai_str)

                if dt_fin and is_naive(dt_fin): dt_fin = make_aware(dt_fin)

                if dt_fin and dt_fin <= now():

                    return JsonResponse({'error': "La date et l'heure de fin du cours d'essai doivent être postérieures au moment présent."}, status=400)

                engagement.date_heure_fin_essai = dt_fin

            engagement.description_essai = data.get('description_essai', '')

        else:
            engagement.plateforme_visio_preferee = data.get('plateforme_visio', '')

            budget = data.get('budget')

            if budget: engagement.budget_convenu = budget

            engagement.frequence_hebdomadaire = data.get('frequence', '')

            engagement.duree_seance = data.get('duree_seance', '')

            engagement.duree_mois = data.get('duree_mois')

            date_debut_str = data.get('date_debut')

            if date_debut_str:

                from django.utils.dateparse import parse_date

                from django.utils.timezone import localdate

                d_debut = parse_date(date_debut_str)

                if d_debut and d_debut < localdate():

                    return JsonResponse({'error': "La date de début ne peut pas être antérieure à aujourd'hui."}, status=400)

                engagement.date_debut = d_debut

                

        engagement.save()

        

        # Lier les enfants (ManyToManyField)

        enfant_id = data.get('enfant_id')
        nouveau_prenom_enfant = data.get('nouveau_prenom_enfant')
        
        from .models import Enfant
        enfant = None

        if enfant_id and str(enfant_id).isdigit():

            try:

                enfant = Enfant.objects.get(id=int(enfant_id))

                # Vérifier que l'enfant appartient bien au parent (sécurité)

                if hasattr(request.user, 'parent') and enfant.parent != request.user.parent:
                    enfant = None

            except (Enfant.DoesNotExist, ValueError):

                pass

        if not enfant and nouveau_prenom_enfant and hasattr(request.user, 'parent'):
            prenom = nouveau_prenom_enfant.strip()
            if prenom:
                enfant = Enfant.objects.create(
                    parent=request.user.parent,
                    prenom=prenom,
                    classe=data.get('classe', ''),
                    matieres=raw_matiere,
                    mode_de_cours=data.get('course_mode', ''),
                    quartier_ville=q_obj
                )

        if enfant:
            engagement.enfants_concernes.clear()
            engagement.enfants_concernes.add(enfant)

        # Fallback : si aucun enfant n'est lié et que le parent n'en a qu'un seul

        if not engagement.enfants_concernes.exists() and hasattr(request.user, 'parent'):

            enfants = request.user.parent.enfants.all()

            if enfants.count() == 1:

                engagement.enfants_concernes.add(enfants.first())



        engagement.save()

        # --- PROFILAGE PROGRESSIF APPRENANT ---
        if hasattr(request.user, 'apprenant') and request.user.profile.role == Profile.ROLE_APPRENANT:
            apprenant = request.user.apprenant
            # Mise à jour des informations si elles ne sont pas encore renseignées
            if not apprenant.classe and data.get('classe'):
                apprenant.classe = data.get('classe')
            if not apprenant.matieres_recherchees and raw_matiere:
                apprenant.matieres_recherchees = raw_matiere
            if not apprenant.preference_de_cours and data.get('course_mode'):
                apprenant.preference_de_cours = data.get('course_mode')
            if not apprenant.quartier_ville and q_obj:
                apprenant.quartier_ville = q_obj
            apprenant.save()

        # --- DEBUT NOTIFICATION WHATSAPP PROFESSEUR ---
        if is_new_engagement:
            import threading

            from .services import send_whatsapp_notification

            # EngagementType est déjà disponible au niveau global ou local selon le contexte du fichier

            

            teacher_phone = getattr(engagement.professeur, 'telephone_whatsapp', None)

            if not teacher_phone and hasattr(engagement.professeur, 'user'):

                if hasattr(engagement.professeur.user, 'parent'):

                    teacher_phone = getattr(engagement.professeur.user.parent, 'numero_whatsapp', None)

                elif hasattr(engagement.professeur.user, 'apprenant'):

                    teacher_phone = getattr(engagement.professeur.user.apprenant, 'telephone', None)

                

            if teacher_phone:

                prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip()

                type_str = "un cours d'ESSAI GRATUIT" if engagement.type_engagement == EngagementType.ESSAI else "une proposition d'ENGAGEMENT STANDARD"

                matiere_str = engagement.matiere

                

                msg_body = (

                    f"Bonjour Professeur {prof_name}, Bonne nouvelle ! Vous avez reçu {type_str} "

                    f"de la part d'un parent pour la matière {matiere_str}. "

                    "Connectez-vous vite sur profchezvousapp.com pour consulter les détails et accepter la demande. "

                    "L'équipe Prof Chez Vous."

                )

                # Envoi asynchrone pour ne pas bloquer la réponse HTTP

                threading.Thread(target=send_whatsapp_notification, args=(teacher_phone, msg_body)).start()

        # --- FIN NOTIFICATION WHATSAPP PROFESSEUR ---



        # --- DEBUT NOTIFICATION EMAIL PROFESSEUR ---

        if is_new_engagement and engagement.type_engagement == EngagementType.ESSAI:

            from .utils_emails import send_essai_scheduled_email

            professor_user = engagement.professeur.user

            send_essai_scheduled_email(professor_user, engagement)

        # --- FIN NOTIFICATION EMAIL PROFESSEUR ---



        return JsonResponse({

            'success': True,

            'message': 'Votre proposition d\'engagement a été enregistrée avec succès.',

            'engagement_id': engagement.id

        })

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)





@csrf_exempt

@login_required

@require_http_methods(["POST"])

@transaction.atomic

def api_engagement_action(request, engagement_id):

    """API pour qu'un professeur accepte ou refuse un engagement."""

    from .choices import StatutGeneral, ConversationStatus, EngagementType

    from .models import Engagement, Conversation, Message

    

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    # Sécurité: Seul le professeur concerné peut agir

    if not hasattr(request.user, 'teacher_profile') or engagement.professeur != request.user.teacher_profile:

        return JsonResponse({'error': 'Action non autorisée'}, status=403)

        

    try:

        data = json.loads(request.body)

        action = data.get('action') # 'accepter' ou 'refuser'

        

        # Sécurité: Ne pas agir sur un engagement déjà traité

        if engagement.statut_general not in [StatutGeneral.EN_ATTENTE, StatutGeneral.ESSAI_PROGRAMME]:

            return JsonResponse({'error': 'Cet engagement a déjà été traité.'}, status=400)



        if action == 'accepter':

            if engagement.type_engagement == EngagementType.ESSAI:

                engagement.statut_general = StatutGeneral.ESSAI_CONFIRME

            else:

                engagement.statut_general = StatutGeneral.CONFIRME

            engagement.date_confirmation = timezone.now()
            try:
                from .services_fiabilite import attribuer_points_reactivite
                attribuer_points_reactivite(engagement, engagement.date_confirmation)
            except Exception:
                pass

            

            # Calcul du temps de réponse (en minutes)

            from decimal import Decimal

            diff = engagement.date_confirmation - engagement.date_creation

            engagement.temps_reponse_prof = Decimal(str(round(diff.total_seconds() / 60, 2)))

            

            # 1. Trouver ou Créer la conversation (plus robuste que get_or_create)

            conversation = Conversation.objects.filter(

                professeur=engagement.professeur,

                parent=engagement.parent_apprenant

            ).first()

            

            if not conversation:

                conversation = Conversation.objects.create(

                    professeur=engagement.professeur,

                    parent=engagement.parent_apprenant,

                    statut_conversation=ConversationStatus.ENGAGEMENT_EN_COURS

                )

            # Toujours garantir l'ajout des participants au ManyToMany
            if engagement.professeur and engagement.professeur.user:
                conversation.participants.add(engagement.professeur.user)
            if engagement.parent_apprenant:
                conversation.participants.add(engagement.parent_apprenant)

            

            # 2. Lier l'engagement à la conversation

            engagement.conversation = conversation

            

            # 3. Mettre à jour l'engagement actif de la conversation

            conversation.engagement_actif = engagement

            conversation.save()

            

            # 4. Mettre à jour les stats du professeur

            teacher = engagement.professeur

            teacher.nb_engagements_confirmes = Engagement.objects.filter(

                professeur=teacher, 

                statut_general=StatutGeneral.CONFIRME

            ).exclude(type_engagement=EngagementType.ESSAI).count()

            

            # Message automatique supprimé selon la demande


            # Mise à jour du temps de réponse moyen (basé uniquement sur les essais)

            from .choices import EngagementType

            responses = Engagement.objects.filter(

                professeur=teacher, 

                temps_reponse_prof__isnull=False,

                type_engagement=EngagementType.ESSAI

            ).values_list('temps_reponse_prof', flat=True)

            

            if responses:

                total_time = sum(responses)

                if engagement.type_engagement == EngagementType.ESSAI:

                    total_time += engagement.temps_reponse_prof

                    teacher.temps_moyen_reponse = total_time / (len(responses) + 1)

                else:

                    teacher.temps_moyen_reponse = total_time / len(responses)

            elif engagement.type_engagement == EngagementType.ESSAI:

                teacher.temps_moyen_reponse = engagement.temps_reponse_prof

            

            teacher.save()

            engagement.save()

            

            # --- DEBUT NOTIFICATION WHATSAPP PARENT ---

            import threading

            from .services import send_whatsapp_notification

            

            parent_phone = None

            if hasattr(engagement.parent_apprenant, 'parent'):

                parent_phone = getattr(engagement.parent_apprenant.parent, 'numero_whatsapp', None)

            elif hasattr(engagement.parent_apprenant, 'apprenant'):

                parent_phone = getattr(engagement.parent_apprenant.apprenant, 'telephone', None)

                

            if parent_phone:

                parent_name = engagement.parent_apprenant.first_name or "Parent"

                prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip()

                type_str = "votre cours d'essai" if engagement.type_engagement == EngagementType.ESSAI else "votre engagement standard"

                

                msg_body = (

                    f"Bonjour {parent_name}, Le Professeur {prof_name} vient de CONFIRMER {type_str} "

                    f"pour votre enfant ! Vous pouvez dès à présent vous connecter sur votre espace pour consulter son planning de cours. "

                    "Merci pour votre confiance, L'équipe Prof Chez Vous."

                )

                # Envoi asynchrone

                threading.Thread(target=send_whatsapp_notification, args=(parent_phone, msg_body)).start()

            # --- FIN NOTIFICATION WHATSAPP PARENT ---



            # --- DEBUT NOTIFICATION EMAIL PARENT/APPRENANT ---

            if engagement.type_engagement == EngagementType.ESSAI:

                from .utils_emails import send_essai_confirmed_email

                parent_user = engagement.parent_apprenant

                send_essai_confirmed_email(parent_user, engagement)

            # --- FIN NOTIFICATION EMAIL PARENT/APPRENANT ---



            return JsonResponse({
                'success': True,
                'message': 'Engagement accepté',
                'conversation_id': conversation.id,
                'is_essai': engagement.type_engagement == EngagementType.ESSAI,
            })

            

        elif action == 'refuser':

            engagement.statut_general = StatutGeneral.REFUSE

            engagement.save()

            return JsonResponse({'success': True, 'message': 'Engagement refusé'})

            

        else:

            return JsonResponse({'error': 'Action inconnue'}, status=400)

            

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)





@login_required

def conversation_detail(request, conversation_id):

    """Page de discussion privée entre deux participants."""

    from .choices import StatutGeneral, TypeAbonnement

    from .models import Conversation, Message, Profile as Role

    from django.contrib import messages as django_messages

    

    conversation = get_object_or_404(Conversation, id=conversation_id)

    

    # Sécurité: Vérification que l'utilisateur est bien participant
    if request.user not in conversation.participants.all():
        is_user_prof = hasattr(request.user, 'teacher_profile') and conversation.professeur == request.user.teacher_profile
        is_user_parent = (conversation.parent == request.user)
        if is_user_prof or is_user_parent:
            conversation.participants.add(request.user)
        else:
            django_messages.error(request, "Accès non autorisé à cette conversation.")
            return redirect("messagerie")

    

    # Vérification que l'utilisateur a un profil valide

    try:

        user_profile = request.user.profile

    except Role.DoesNotExist:

        django_messages.error(request, "Profil utilisateur incomplet. Veuillez finaliser votre compte.")

        return redirect("finalisation_compte")

        

    # Charger les messages avec marquage de changement de date

    raw_messages = conversation.messages.all().order_by("date_envoi")

    chat_messages = []

    last_date = None

    has_shown_finalization_badge = False

    

    eng = conversation.engagement_actif
    if eng:
        eng.check_and_update_essai_status()
        
    # Déterminer le rôle

    user_role = request.user.profile.role if hasattr(request.user, 'profile') else None

    

    # Vérifier l'abonnement via la propriété current_plan (gère l'expiration)

    from .choices import TypeAbonnement, Localisation, EngagementType

    is_premium = (

        hasattr(request.user, 'profile')

        and request.user.profile.current_plan == TypeAbonnement.ACCESS_PREMIUM

    )

    is_trial = eng and eng.type_engagement == EngagementType.ESSAI

    

    for msg in raw_messages:

        # Masquage Paywall supprimé (La messagerie est désormais normale, fluide et accessible à tous)

        msg.is_locked = False

        

        msg_date = msg.date_envoi.date()

        msg.changed_date = (msg_date != last_date)

        

        if eng and eng.date_finalisation and msg.date_envoi >= eng.date_finalisation and not has_shown_finalization_badge:

            msg.is_first_after_finalization = True

            msg.date_finalisation_display = eng.date_finalisation

            has_shown_finalization_badge = True

        else:

            msg.is_first_after_finalization = False

            

        chat_messages.append(msg)

        last_date = msg_date

    

    # Marquer la conversation comme lue selon le rôle

    if user_profile.role in [Role.ROLE_PARENT, Role.ROLE_APPRENANT]:

        conversation.conversation_lue_par_parent = True

    elif user_profile.role == Role.ROLE_PROF:

        conversation.conversation_lue_par_prof = True

    conversation.save()

    

    # Marquer les messages reçus comme lus (messages où l'utilisateur est destinataire)

    conversation.messages.filter(destinataire=request.user, lu=False).update(

        lu=True, date_lecture=timezone.now()

    )

    

    # Engagements liés

    linked_engagements = conversation.engagements.prefetch_related('enfants_concernes').order_by("-date_creation")

    

    # Logique de blocage (cohérente avec api_send_message)

    is_blocked = False

    hide_input = False

    blocking_message = ""

    # eng, is_premium, is_trial, user_role sont déjà définis plus haut

    

    from .models import Profile

    is_user_prof = (user_role == Profile.ROLE_PROF) or (conversation.professeur and request.user == conversation.professeur.user)
    is_special_user = bool(request.user.email and request.user.email.strip().lower() == 'c0645546@gmail.com')
    can_upload_media = bool(is_user_prof or is_special_user or is_premium)



    if eng and user_role in ['PARENT', 'APPRENANT']:

        # 1. Bloqué si en attente ou refusé

        if eng.statut_general in ['EN_ATTENTE', 'REFUSE']:

            is_blocked = True

            hide_input = True

            blocking_message = "En attente de la confirmation du professeur." if eng.statut_general == 'EN_ATTENTE' else "Cet engagement a été refusé."

        # Plus de blocage lié au paiement.

                

    is_eligible_to_finalize = True  # On autorise par défaut



    # Autres infos pour le header

    if request.user == conversation.parent:

        other_user = conversation.professeur.user if conversation.professeur else None

    else:

        other_user = conversation.parent

    

    other_profile_obj = None

    if other_user:

        if hasattr(other_user, 'teacher_profile'):

            other_profile_obj = other_user.teacher_profile

        elif hasattr(other_user, 'parent'):

            other_profile_obj = other_user.parent

        elif hasattr(other_user, 'apprenant'):

            other_profile_obj = other_user.apprenant

    

    # Enfants du parent pour le filtre

    parent_children = []

    if user_role == Role.ROLE_PARENT and hasattr(request.user, 'parent'):

        parent_children = request.user.parent.enfants.all()

    elif user_role == Role.ROLE_PROF and conversation.parent and hasattr(conversation.parent, 'parent'):

        parent_children = conversation.parent.parent.enfants.all()

        

    # Nom à afficher (règles dynamiques)

    eng = conversation.engagement_actif

    other_role = other_user.profile.role if other_user and hasattr(other_user, 'profile') else None

    

    if other_role == Role.ROLE_PROF:

        p = conversation.professeur

        raw_name = f"{p.prenom} {p.nom}" if p else "Inconnu"

        if len(raw_name) > 20: raw_name = raw_name[:18] + "..."

        display_name = f"Prof. {raw_name}"

    elif other_role == Role.ROLE_APPRENANT:

        display_name = other_user.get_full_name() or other_user.username

    elif other_role == Role.ROLE_PARENT:

        enfants_liste = []

        if eng and eng.enfants_concernes.exists():

            enfants_liste = eng.enfants_concernes.all()

        if not enfants_liste:

            # Chercher un autre engagement dans cette conversation

            for e in conversation.engagements.all():

                if e.enfants_concernes.exists():

                    enfants_liste = e.enfants_concernes.all()

                    break

        if not enfants_liste and hasattr(other_user, 'parent'):

            # Prendre le premier enfant du parent par défaut

            enfants_liste = other_user.parent.enfants.all()

            

        if enfants_liste:

            enfants_names = ", ".join([e.prenom for e in enfants_liste])

            if len(enfants_names) > 18: enfants_names = enfants_names[:16] + "..."

            display_name = f"Parent de {enfants_names}"

        else:

            p_name = other_user.get_full_name() or other_user.username

            if len(p_name) > 15: p_name = p_name[:13] + "..."

            display_name = f"Parent ({p_name})"

    else:

        display_name = "Interlocuteur PCV"



    display_initial = "?"
    if other_role == Role.ROLE_PROF:
        display_initial = conversation.professeur.prenom[0].upper() if conversation.professeur and conversation.professeur.prenom else (conversation.professeur.nom[0].upper() if conversation.professeur and conversation.professeur.nom else "P")
    elif other_user:
        parent_name = ""
        if hasattr(other_user, 'parent') and other_user.parent.nom:
            parent_name = other_user.parent.nom.strip()
        elif hasattr(other_user, 'apprenant') and other_user.apprenant.nom:
            parent_name = other_user.apprenant.nom.strip()
        if not parent_name:
            if other_user.last_name:
                parent_name = other_user.last_name.strip()
            elif other_user.first_name:
                parent_name = other_user.first_name.strip()
            elif other_user.username:
                parent_name = other_user.username.strip()
        display_initial = parent_name[0].upper() if parent_name else "P"

    from .choices import ClassLevel, CourseMode, DureeSeance, FrequenceHebdomadaire, PeriodeEngagement

    return render(request, "core/conversation_detail.html", {
        "conversation": conversation,
        "display_initial": display_initial,

        "messages": chat_messages,

        "engagements": linked_engagements,

        "is_blocked": is_blocked,

        "hide_input": hide_input,

        "is_eligible_to_finalize": is_eligible_to_finalize,

        "blocking_message": blocking_message,

        "other_participant": other_user,

        "other_profile": other_profile_obj,

        "display_name": display_name,

        "parent_children": parent_children,

        "role": user_role,

        "is_user_prof": is_user_prof,

        "is_premium": is_premium,
        "is_special_user": is_special_user,
        "can_upload_media": can_upload_media,

        "ROLE_PROF": Role.ROLE_PROF,

        "ROLE_PARENT": Role.ROLE_PARENT,

        "ROLE_APPRENANT": Role.ROLE_APPRENANT,

        "CHOICES_CLASSE": ClassLevel.CHOICES,

        "CHOICES_MODE": CourseMode.CHOICES,

        "CHOICES_DUREE": DureeSeance.CHOICES,

        "CHOICES_FREQ": FrequenceHebdomadaire.CHOICES,

        "CHOICES_PERIODE": PeriodeEngagement.CHOICES,

        "CHOICES_LOCALISATION": Localisation.CHOICES,

    })





@login_required

@require_http_methods(["POST"])

def api_send_message(request, conversation_id):

    """API pour envoyer un message dans une conversation."""

    from .models import Conversation, Message

    from django.utils import timezone

    from datetime import timedelta

    

    conversation = get_object_or_404(Conversation, id=conversation_id)

    

    # Sécurité stricte

    if request.user not in conversation.participants.all():

        return JsonResponse({'error': 'Non autorisé'}, status=403)

    

    # Suppression de la validation anti-spam stricte (5 msg/min) pour permettre 

    # des envois successifs fluides aux utilisateurs autorisés (Premium/Payé).

        

    # Vérifier le blocage (même logique que conversation_detail)

    from .choices import TypeAbonnement, EngagementType

    user_role = None

    try:

        user_role = request.user.profile.role

    except Exception:

        pass



    if user_role in ['PARENT', 'APPRENANT']:

        active_eng = conversation.engagement_actif

        if active_eng:

            if active_eng.statut_general in ['EN_ATTENTE', 'REFUSE']:

                return JsonResponse({'error': 'En attente de la confirmation du professeur.' if active_eng.statut_general == 'EN_ATTENTE' else 'Cet engagement a été refusé.'}, status=403)

            # Plus de blocage lié au paiement.



    try:
        texte = request.POST.get('texte', '').strip()
        fichiers = request.FILES.getlist('fichiers') or request.FILES.getlist('fichier')

        # Validation renforcée du contenu
        if not texte and not fichiers:
            return JsonResponse({'error': 'Un message ou un fichier est requis'}, status=400)

        if texte and len(texte) > 2000:
            return JsonResponse({'error': 'Le message ne peut pas dépasser 2000 caractères'}, status=400)

        if request.user == conversation.parent:
            destinataire = conversation.professeur.user if conversation.professeur else None
        else:
            destinataire = conversation.parent

        if not destinataire:
            return JsonResponse({'error': 'Destinataire introuvable (profil incomplet ou supprimé).'}, status=400)

        from .choices import MessageType

        # Vérification des autorisations d'envoi de médias (Pass Access+ ou Prof ou spécial)
        is_user_prof = (user_role == 'PROF') or (hasattr(request.user, 'profile') and request.user.profile.role == 'PROF') or (conversation.professeur and request.user == conversation.professeur.user) or hasattr(request.user, 'teacher_profile')
        is_special_user = bool(request.user.email and request.user.email.strip().lower() == 'c0645546@gmail.com')
        is_premium = hasattr(request.user, 'profile') and request.user.profile.current_plan == TypeAbonnement.ACCESS_PREMIUM
        can_upload_media = bool(is_user_prof or is_special_user or is_premium)

        if fichiers and not can_upload_media:
            return JsonResponse({
                'error': "L'envoi de photos, fichiers et notes vocales est réservé aux abonnés du Pass Access+ (2 500 F/mois)."
            }, status=403)

        # Limite à 5 fichiers maximum par envoi et 10 Mo max par fichier
        fichiers = fichiers[:5]
        MAX_FILE_SIZE = 10 * 1024 * 1024  # 10 Mo
        for f_check in fichiers:
            if f_check.size > MAX_FILE_SIZE:
                taille_mo = round(f_check.size / (1024 * 1024), 1)
                return JsonResponse({
                    'error': f"Le fichier « {f_check.name} » ({taille_mo} Mo) dépasse la limite autorisée de 10 Mo."
                }, status=400)

        created_messages = []

        if fichiers:
            for idx, fichier in enumerate(fichiers):
                content_type = (getattr(fichier, 'content_type', '') or '').lower()
                fname = (fichier.name or '').lower()
                is_audio = content_type.startswith('audio/') or fname.endswith(('.webm', '.ogg', '.mp3', '.m4a', '.wav', '.aac')) or 'vocal_' in fname
                is_image = not is_audio and (content_type.startswith('image/') or fname.endswith(('.jpg', '.jpeg', '.png', '.webp', '.gif')))

                if is_audio:
                    msg_type = MessageType.AUDIO
                    prefix = "🎙️ Note vocale"
                elif is_image:
                    msg_type = MessageType.IMAGE
                    prefix = "📷 Photo"
                else:
                    msg_type = MessageType.DOCUMENT
                    prefix = "📄 Fichier"

                # Le texte est attaché au premier message s'il y a plusieurs photos
                msg_caption = texte if idx == 0 else ""

                msg = Message.objects.create(
                    conversation=conversation,
                    auteur=request.user,
                    destinataire=destinataire,
                    contenu_texte=msg_caption,
                    contenu_media=fichier,
                    type_message=msg_type
                )
                created_messages.append(msg)

            last_msg = created_messages[-1]
            if len(fichiers) > 1:
                has_docs = any(not (getattr(f, 'content_type', '').startswith('image/') or (f.name or '').lower().endswith(('.jpg', '.jpeg', '.png', '.webp', '.gif'))) for f in fichiers)
                badge = f"📁 {len(fichiers)} fichiers" if has_docs else f"📷 {len(fichiers)} photos"
                conv_preview = f"{badge} : {texte}" if texte else badge
            else:
                conv_preview = f"{prefix} {texte}" if texte else prefix

            conversation.dernier_message_texte = conv_preview
            conversation.dernier_message_date = last_msg.date_envoi
            conversation.dernier_message_auteur = request.user
        else:
            msg = Message.objects.create(
                conversation=conversation,
                auteur=request.user,
                destinataire=destinataire,
                contenu_texte=texte,
                type_message=MessageType.TEXTE
            )
            created_messages.append(msg)
            conversation.dernier_message_texte = texte
            conversation.dernier_message_date = msg.date_envoi
            conversation.dernier_message_auteur = request.user

        if request.user == conversation.parent:
            conversation.conversation_lue_par_prof = False
        else:
            conversation.conversation_lue_par_parent = False

        conversation.save()

        # Envoi d'email de notification en arrière-plan
        import threading
        from .utils_emails import send_new_message_email
        preview_text = conversation.dernier_message_texte
        threading.Thread(
            target=send_new_message_email,
            args=(destinataire, request.user, preview_text, conversation.id)
        ).start()

        last_m = created_messages[-1]
        file_url = last_m.contenu_media.url if last_m.contenu_media else None
        file_name = last_m.contenu_media.name.split('/')[-1] if last_m.contenu_media else None

        return JsonResponse({
            'success': True,
            'message_id': last_m.id,
            'messages': [
                {
                    'id': m.id,
                    'type_message': m.type_message,
                    'fichier_url': m.contenu_media.url if m.contenu_media else None,
                    'fichier_nom': m.contenu_media.name.split('/')[-1] if m.contenu_media else None,
                    'text': m.contenu_texte,
                    'date': timezone.localtime(m.date_envoi).strftime("%H:%M")
                }
                for m in created_messages
            ],
            'type_message': last_m.type_message,
            'fichier_url': file_url,
            'fichier_nom': file_name,
            'date': timezone.localtime(last_m.date_envoi).strftime("%H:%M")
        })

        

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)





@login_required

@require_http_methods(["GET"])

def api_fetch_new_messages(request, conversation_id):

    """API pour récupérer les nouveaux messages (Polling AJAX)."""

    from .models import Conversation

    from django.utils import timezone

    

    conversation = get_object_or_404(Conversation, id=conversation_id)

    

    if request.user not in conversation.participants.all():

        return JsonResponse({'error': 'Non autorisé'}, status=403)

        

    last_msg_id = request.GET.get('last_msg_id', 0)

    try:

        last_msg_id = int(last_msg_id)

    except ValueError:

        last_msg_id = 0

        

    new_messages = conversation.messages.filter(id__gt=last_msg_id).order_by('date_envoi')

    

    # Marquer les messages reçus comme lus

    if new_messages.exists():

        unread_received = new_messages.filter(destinataire=request.user, lu=False)

        if unread_received.exists():

            unread_received.update(lu=True, date_lecture=timezone.now())

            

        try:

            user_profile = request.user.profile

            if user_profile.role in ['PARENT', 'APPRENANT']:

                conversation.conversation_lue_par_parent = True

            elif user_profile.role == 'PROF':

                conversation.conversation_lue_par_prof = True

            conversation.save(update_fields=['conversation_lue_par_parent', 'conversation_lue_par_prof'])

        except Exception:

            pass



    # Gérer newly_read: les messages de l'utilisateur qui étaient non lus et qui sont passés à lu

    unread_ids_str = request.GET.get('unread_ids', '')

    newly_read = []

    if unread_ids_str:

        unread_ids = [int(x) for x in unread_ids_str.split(',') if x.strip().isdigit()]

        if unread_ids:

            newly_read = list(conversation.messages.filter(id__in=unread_ids, lu=True).values_list('id', flat=True))



    from .choices import TypeAbonnement, EngagementType

    eng = conversation.engagement_actif

    user_role = request.user.profile.role if hasattr(request.user, 'profile') else None

    is_premium = (

        hasattr(request.user, 'profile')

        and request.user.profile.current_plan == TypeAbonnement.ACCESS_PREMIUM

    )

    is_user_prof = (user_role == 'PROF') or (hasattr(request.user, 'profile') and request.user.profile.role == 'PROF') or (conversation.professeur and request.user == conversation.professeur.user) or hasattr(request.user, 'teacher_profile')
    is_special_user = bool(request.user.email and request.user.email.strip().lower() == 'c0645546@gmail.com')
    can_access_media = bool(is_user_prof or is_special_user or is_premium)

    is_trial = eng and eng.type_engagement == EngagementType.ESSAI

    

    messages_data = []

    for msg in new_messages:

        texte = msg.contenu_texte

        is_mine = (msg.auteur == request.user)
        is_media_locked = bool(msg.contenu_media and not is_mine and not can_access_media)

        file_url = None if is_media_locked else (msg.contenu_media.url if msg.contenu_media else None)
        file_name = None if is_media_locked else (msg.contenu_media.name.split('/')[-1] if msg.contenu_media else None)

        is_locked = False

        messages_data.append({
            'id': msg.id,
            'text': texte,
            'type_message': msg.type_message,
            'fichier_url': file_url,
            'fichier_nom': file_name,
            'is_media_locked': is_media_locked,
            'date': timezone.localtime(msg.date_envoi).strftime("%H:%M"),
            'is_mine': is_mine,
            'lu': msg.lu,
            'is_locked': is_locked
        })

        

    return JsonResponse({

        'messages': messages_data, 

        'newly_read': newly_read,

        'is_blocked': False,

        'blocking_message': ""

    })





@login_required

@require_http_methods(["POST"])

def api_update_engagement(request, engagement_id):

    """API pour modifier les termes d'un engagement (Parent)"""

    from .models import Engagement, Enfant

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    if engagement.parent_apprenant != request.user:

        return JsonResponse({'error': 'Non autorisé'}, status=403)

        

    try:

        data = json.loads(request.body)

        engagement.matiere = data.get('matiere', engagement.matiere)

        engagement.budget_convenu = data.get('budget', engagement.budget_convenu)

        engagement.frequence_hebdomadaire = data.get('frequence', engagement.frequence_hebdomadaire)

        engagement.duree_seance = data.get('duree_seance', engagement.duree_seance)

        engagement.classe = data.get('classe', engagement.classe)

        engagement.mode_de_cours = data.get('mode', engagement.mode_de_cours)

        engagement.periode_engagement = data.get('periode', engagement.periode_engagement)

        engagement.duree_mois = data.get('duree_mois', engagement.duree_mois)

        loc_val = str(data.get('localisation', engagement.localisation_option)).strip()
        if loc_val.isdigit():
            from .models import Quartier
            q = Quartier.objects.filter(id=int(loc_val)).first()
            if q:
                loc_val = f"{q.nom} ({q.ville})" if q.ville else q.nom
        engagement.localisation_option = loc_val

        # Sécurité : indications géographiques uniquement pour les essais (anti-contournement)

        if engagement.type_engagement == EngagementType.ESSAI:

            engagement.indications_geographiques = data.get('indications_geographiques', engagement.indications_geographiques)

        else:

            engagement.indications_geographiques = ''

        engagement.plateforme_visio_preferee = data.get('visio', engagement.plateforme_visio_preferee)

        

        enfant_id = data.get('enfant_id')

        if enfant_id:

            enfant = Enfant.objects.filter(id=enfant_id).first()

            if enfant:

                engagement.enfants_concernes.set([enfant])

        else:

            engagement.enfants_concernes.clear()



        engagement.save()

        return JsonResponse({'success': True})

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)





@login_required

@require_http_methods(["POST"])

def api_finalize_engagement(request, engagement_id):

    """API pour qu'un parent finalise un engagement après accord."""

    from .choices import StatutGeneral

    from .models import Engagement

    

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    if engagement.parent_apprenant != request.user:

        return JsonResponse({'error': 'Action non autorisée'}, status=403)

        

    try:
        engagement.statut_general = StatutGeneral.FINALISE
        engagement.save()
        get_or_create_engagement_conversation(engagement)

        

        # Mettre à jour stats prof

        teacher = engagement.professeur

        teacher.nb_engagements_finalises = Engagement.objects.filter(professeur=teacher, statut_general=StatutGeneral.FINALISE).count()

        teacher.save()

        

        return JsonResponse({'success': True, 'message': 'Engagement finalisé avec succès'})

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)



@login_required

@require_http_methods(["POST"])

def api_mark_popup_partage_vu(request):

    """API pour marquer le popup d'incitation au partage comme vu par le professeur."""

    if not hasattr(request.user, 'role') or request.user.role != 'PROFESSEUR':

        return JsonResponse({'error': 'Action non autorisée'}, status=403)

        

    try:

        prof = request.user.teacher_profile

        prof.popup_partage_vu = True

        prof.save(update_fields=['popup_partage_vu'])

        return JsonResponse({'success': True})

    except Exception as e:

        import traceback
        traceback.print_exc()
        return JsonResponse({'error': str(e)}, status=500)



# --- ADMIN DASHBOARD (SPA & API) ---

from django.utils import timezone

from datetime import timedelta

from django.db.models import Avg, Count

from .models import Evaluation


from django.http import FileResponse, Http404

@login_required
def admin_telecharger_photo_hd(request, prof_id):
    if not request.user.is_superuser:
        raise Http404("Accès refusé")
    
    prof = get_object_or_404(TeacherProfile, pk=prof_id)
    if not prof.photo_de_profil:
        raise Http404("Aucune photo disponible")
    
    # Ouvre le fichier original directement depuis le stockage (Cloudinary)
    try:
        import requests
        from django.http import HttpResponse
        
        # Cloudinary direct stream to avoid potential 'open()' issues on remote storage
        response = requests.get(prof.photo_de_profil.url, stream=True)
        if response.status_code == 200:
            file_ext = prof.photo_de_profil.name.split('.')[-1] if '.' in prof.photo_de_profil.name else 'jpg'
            file_name = f"photo_hd_{prof.prenom}_{prof.nom}.{file_ext}"
            
            http_response = HttpResponse(response.raw, content_type=response.headers.get('content-type'))
            http_response['Content-Disposition'] = f'attachment; filename="{file_name}"'
            return http_response
        else:
            raise Http404("Fichier distant introuvable")
    except Exception as e:
        # Fallback to standard Django FileResponse
        file_ext = prof.photo_de_profil.name.split('.')[-1] if '.' in prof.photo_de_profil.name else 'jpg'
        file_name = f"photo_hd_{prof.prenom}_{prof.nom}.{file_ext}"
        return FileResponse(
            prof.photo_de_profil.open('rb'), 
            as_attachment=True, 
            filename=file_name
        )


@login_required
def debug_admin_pcv(request):

    """Point d'entrée du dashboard administrateur"""
    if not request.user.is_superuser:
        return redirect('home')

    return render(request, "core/admin_dashboard/base.html")



def admin_api_accueil(request):
    """Retourne le HTML partiel pour l'accueil du dashboard (Optimisé Neon Serverless)"""
    from django.core.cache import cache

    # OPTIMISATION NEON : Mise en cache des stats du dashboard admin pendant 1 heure (avec rafraîchissement forcé)
    force_refresh = request.GET.get('force') == '1'
    context = None if force_refresh else cache.get('admin_dashboard_context')

    if not context:
        from django.contrib.auth import get_user_model
        User = get_user_model()

        # 1. Statistiques Globales
        total_inscrits = User.objects.filter(is_superuser=False).count()
        total_parents = Profile.objects.filter(role=Profile.ROLE_PARENT).count()
        total_apprenants = Profile.objects.filter(role=Profile.ROLE_APPRENANT).count()
        total_professeurs = Profile.objects.filter(role=Profile.ROLE_PROF).count()

        total_users_avec_role = total_parents + total_apprenants + total_professeurs
        total_incomplets = total_inscrits - total_users_avec_role

        engagements = Engagement.objects.all()
        stats_engagements = engagements.values('statut_general').annotate(count=Count('id'))
        dict_engagements = {stat['statut_general']: stat['count'] for stat in stats_engagements}
        total_engagements = sum(dict_engagements.values())

        evaluations = Evaluation.objects.all()
        total_evaluations = evaluations.count()
        moyenne_generale = evaluations.aggregate(Avg('note'))['note__avg'] or 0

        from .models import Seance, Message, PageAnalytics
        from .choices import EngagementType

        total_seances = Seance.objects.count()
        total_messages = Message.objects.count()

        # Exploitation directe de dict_engagements (évite 4 requêtes de scan redondantes sur Engagement)
        essais_programmes = dict_engagements.get(StatutGeneral.ESSAI_PROGRAMME, 0)
        essais_confirmes = dict_engagements.get(StatutGeneral.ESSAI_CONFIRME, 0)
        essais_realises = dict_engagements.get(StatutGeneral.ESSAI_REALISE, 0)
        engagements_finalises = dict_engagements.get(StatutGeneral.FINALISE, 0) + dict_engagements.get(StatutGeneral.ENGAGEMENT_FINALISE, 0)

        taux_conversion = 0
        if essais_realises > 0:
            taux_conversion = round((engagements_finalises / essais_realises) * 100, 1)

        # 2. Engagements Prioritaires
        # Condition: Statut "En attente" + Parent/Apprenant Access+ Premium + Délai >= 30 min
        limite_temps = timezone.now() - timedelta(minutes=30)
        engagements_prioritaires = list(Engagement.objects.filter(
            statut_general=StatutGeneral.EN_ATTENTE,
            date_creation__lte=limite_temps,
            parent_apprenant__abonnements__type_abonnement=TypeAbonnement.ACCESS_PREMIUM
        ).select_related('parent_apprenant').distinct())

        context = {
            'total_inscrits': total_inscrits,
            'total_parents': total_parents,
            'total_apprenants': total_apprenants,
            'total_professeurs': total_professeurs,
            'total_incomplets': total_incomplets,
            'total_engagements': total_engagements,
            'dict_engagements': dict_engagements,
            'StatutGeneral': StatutGeneral,
            'total_evaluations': total_evaluations,
            'moyenne_generale': round(moyenne_generale, 1),
            'engagements_prioritaires': engagements_prioritaires,
            'essais_programmes': essais_programmes,
            'essais_confirmes': essais_confirmes,
            'essais_realises': essais_realises,
            'engagements_finalises': engagements_finalises,
            'taux_conversion': taux_conversion,
            'total_seances': total_seances,
            'total_messages': total_messages,
            'vues_page_ressources': PageAnalytics.objects.filter(page_name='Centre de Ressources').values_list('view_count', flat=True).first() or 0,
        }

        # Cache pendant 1 heure (3600 secondes)
        cache.set('admin_dashboard_context', context, 3600)

    return render(request, "core/admin_dashboard/partials/accueil.html", context)



def admin_api_professeurs(request):
    """Retourne le HTML partiel pour la liste des professeurs selon le filtre"""
    from django.db.models import Count, Q, Sum

    statut = request.GET.get('statut', ValidationStatus.EN_ATTENTE)

    base_qs = TeacherProfile.objects.select_related('user').prefetch_related(
        'quartiers_couverts', 'diplomes', 'controles_regularite', 'controles_regularite__engagement'
    ).annotate(
        nb_manquements=Count('controles_regularite', filter=Q(controles_regularite__statut='MANQUEMENT')),
        nb_respectes=Count('controles_regularite', filter=Q(controles_regularite__statut='RESPECTE')),
        total_bilans_manquants=Sum('controles_regularite__bilans_manquants', filter=Q(controles_regularite__statut='MANQUEMENT')),
        points_regularite=Sum('controles_regularite__points_impactes'),
    )

    if statut == 'IRREGULIERS':
        professeurs = base_qs.filter(
            statut_de_validation=ValidationStatus.VALIDE,
            nb_manquements__gt=0,
        ).order_by('-nb_manquements', '-total_bilans_manquants', '-user__date_joined')
    else:
        professeurs = base_qs.filter(
            statut_de_validation=statut
        ).order_by('-user__date_joined')

    context = {
        'professeurs': professeurs,
        'statut_actif': statut,
        'ValidationStatus': ValidationStatus
    }
    return render(request, "core/admin_dashboard/partials/professeurs.html", context)



@csrf_exempt

@require_http_methods(["POST"])

def admin_api_prof_action(request, prof_id):

    """Action sur un professeur (valider, refuser, incomplet, etc.)"""

    try:

        prof = get_object_or_404(TeacherProfile, id=prof_id)

        action = request.POST.get('action')

        

        if action == 'valider':

            prof.statut_de_validation = ValidationStatus.VALIDE

            prof.save()

            # L'email de félicitations est envoyé automatiquement par le model save()

            return JsonResponse({'success': True, 'message': 'Professeur valid\u00e9 avec succ\u00e8s.'})

            

        elif action == 'incomplet':

            raison = request.POST.get('raison', 'Informations incomplètes.')

            prof.message_admin = raison

            prof.statut_de_validation = ValidationStatus.INCOMPLET

            prof.save()

            # L'email de dossier incomplet est envoyé automatiquement par le model save()

            return JsonResponse({'success': True, 'message': 'Statut mis \u00e0 jour et email envoy\u00e9.'})

            

        elif action == 'valider_note':

            note = request.POST.get('note', '')

            print(f"[SIMULATION EMAIL] Email envoyé à {prof.email} avec la note d'évaluation: {note}")

            return JsonResponse({'success': True, 'message': 'Note enregistr\u00e9e et email envoy\u00e9.'})

        return JsonResponse({'success': False, 'error': 'Action non reconnue.'}, status=400)

    except Exception as e:

        import traceback

        traceback.print_exc()

        return JsonResponse({'success': False, 'error': str(e)}, status=500)


def admin_api_videos(request):
    """Retourne le HTML partiel pour la modération des vidéos selon le filtre de statut."""
    from .models import TeacherVideo
    statut = request.GET.get('statut', TeacherVideo.STATUT_EN_ATTENTE)
    search = request.GET.get('q', '').strip()

    videos = TeacherVideo.objects.select_related('teacher', 'teacher__user')

    if statut in [TeacherVideo.STATUT_EN_ATTENTE, TeacherVideo.STATUT_VALIDE, TeacherVideo.STATUT_REFUSE]:
        videos = videos.filter(statut_validation=statut)

    if search:
        videos = videos.filter(
            models.Q(teacher__nom__icontains=search) |
            models.Q(teacher__prenom__icontains=search) |
            models.Q(titre__icontains=search)
        )

    videos = videos.order_by('-date_soumission')

    # Compteurs pour les badges de filtres
    count_attente = TeacherVideo.objects.filter(statut_validation=TeacherVideo.STATUT_EN_ATTENTE).count()
    count_valide = TeacherVideo.objects.filter(statut_validation=TeacherVideo.STATUT_VALIDE).count()
    count_refuse = TeacherVideo.objects.filter(statut_validation=TeacherVideo.STATUT_REFUSE).count()

    context = {
        'videos': videos,
        'statut_actif': statut,
        'search_query': search,
        'count_attente': count_attente,
        'count_valide': count_valide,
        'count_refuse': count_refuse,
        'TeacherVideo': TeacherVideo,
        'site_config': SiteConfiguration.get_solo(),
    }
    return render(request, "core/admin_dashboard/partials/videos.html", context)


@csrf_exempt
@require_http_methods(["POST"])
def admin_api_toggle_video_feature(request):
    """Bascule (active/désactive) l'accès des professeurs à la soumission et gestion des vidéos."""
    config = SiteConfiguration.get_solo()
    action = request.POST.get('action')

    if action == 'toggle':
        config.allow_teacher_video_submissions = not config.allow_teacher_video_submissions
        config.save()
    elif action == 'set':
        state = request.POST.get('state') == 'true'
        config.allow_teacher_video_submissions = state
        config.save()

    status_str = "débloquée (active)" if config.allow_teacher_video_submissions else "bloquée (désactivée)"
    return JsonResponse({
        'success': True,
        'allow_teacher_video_submissions': config.allow_teacher_video_submissions,
        'message': f"Fonctionnalité des vidéos professeur {status_str}."
    })


@csrf_exempt
@require_http_methods(["POST"])
def admin_api_video_action(request, video_id):
    """Action de modération d'une vidéo (valider ou refuser avec suggestions)."""
    from .models import TeacherVideo
    from .utils_emails import send_video_approved_email, send_video_rejected_email
    import threading

    video = get_object_or_404(TeacherVideo, id=video_id)
    action = request.POST.get('action')

    if action == 'valider':
        video.statut_validation = TeacherVideo.STATUT_VALIDE
        video.date_validation = timezone.now()
        if request.user.is_authenticated:
            video.valide_par = request.user
        video.save()

        # Envoi d'email de validation en arrière-plan
        threading.Thread(target=send_video_approved_email, args=(video,)).start()

        return JsonResponse({
            'success': True,
            'message': f"La vidéo de {video.teacher.prenom} {video.teacher.nom} a été validée avec succès. Un email de confirmation lui a été envoyé."
        })

    elif action == 'refuser':
        suggestions = request.POST.get('suggestions', '').strip()
        if not suggestions:
            return JsonResponse({
                'success': False,
                'error': "Veuillez préciser vos conseils et axes d'amélioration pour le professeur."
            }, status=400)

        video.statut_validation = TeacherVideo.STATUT_REFUSE
        video.motif_refus_suggestions = suggestions
        video.date_validation = timezone.now()
        if request.user.is_authenticated:
            video.valide_par = request.user
        video.save()

        # Envoi d'email de refus/suggestions en arrière-plan
        threading.Thread(target=send_video_rejected_email, args=(video, suggestions)).start()

        return JsonResponse({
            'success': True,
            'message': f"La vidéo a été refusée. Les suggestions d'amélioration ont été envoyées par email à {video.teacher.prenom} {video.teacher.nom}."
        })

    return JsonResponse({'error': 'Action non reconnue.'}, status=400)







@login_required

def profil_eleve(request, type_eleve, id_eleve):

    from django.http import Http404

    from .choices import ObjectifMotivation, ObjectifApprenant

    

    obj_dict = dict(ObjectifMotivation.CHOICES)

    obj_dict.update(dict(ObjectifApprenant.CHOICES))

    is_owner = False

    is_teacher = getattr(request.user.profile, 'role', '') == Profile.ROLE_PROF

    eleve_data = {}



    if type_eleve == 'enfant':
        enfant = get_object_or_404(Enfant.objects.select_related('quartier_ville', 'parent'), id=id_eleve)
        
        if hasattr(request.user, 'parent') and enfant.parent == request.user.parent:
            is_owner = True
        elif not is_teacher:
            raise Http404("Profil introuvable ou accès refusé.")
            
        obj_text = enfant.objectif_principal
        objectifs = []
        difficultes = []
        if obj_text and "DIFFICULTÉS:" in obj_text:
            parts = obj_text.split("DIFFICULTÉS:")
            obj_str = parts[0].replace("OBJECTIFS:", "").strip()
            diff_str = parts[1].strip()
            if obj_str:
                # Compatibilité anciens codes (ex: PREPARER_EXAMEN) vs texte libre
                raw_objs = [o.strip() for o in obj_str.split(',') if o.strip()]
                if all(o in obj_dict for o in raw_objs):
                    objectifs = [obj_dict[o] for o in raw_objs]
                else:
                    objectifs = [obj_str]
            if diff_str:
                difficultes = [diff_str]
        elif obj_text:
            objectifs = [obj_text]

        if not difficultes and enfant.besoin_prioritaire:
            difficultes = [enfant.besoin_prioritaire]

        eleve_data = {
            'type': 'enfant',
            'id': enfant.id,
            'nom': enfant.prenom,
            'photo_url': None,
            'quartier_ville': enfant.quartier_ville,
            'classe': enfant.get_classe_display() if hasattr(enfant, 'get_classe_display') else enfant.classe,
            'matieres': enfant.matieres,
            'difficultes': difficultes,
            'objectifs': objectifs
        }
    elif type_eleve == 'apprenant':
        apprenant = get_object_or_404(Apprenant.objects.select_related('quartier_ville', 'user'), id=id_eleve)

        

        if apprenant.user == request.user:

            is_owner = True

        elif not is_teacher:

            raise Http404("Profil introuvable ou accès refusé.")

            

        eleve_data = {

            'type': 'apprenant',

            'id': apprenant.id,

            'nom': apprenant.nom,

            'photo_url': apprenant.photo_de_profil.url if apprenant.photo_de_profil else None,

            'quartier_ville': getattr(apprenant, 'quartier_ville', "Non spécifié"),

            'classe': apprenant.get_classe_display() if hasattr(apprenant, 'get_classe_display') else apprenant.classe,

            'matieres': apprenant.matieres_recherchees,

            'difficultes': [apprenant.description_difficultes] if apprenant.description_difficultes else [],

            'objectifs': [obj_dict.get(o, o) for o in apprenant.objectifs_motivations]

        }

    else:

        raise Http404("Type d'élève invalide.")



    return render(request, "core/profil_eleve.html", {

        "eleve": eleve_data,

        "is_owner": is_owner,

        "is_teacher": is_teacher,

        "missing_info": not eleve_data['difficultes'] or not eleve_data['objectifs']

    })



@login_required

def edit_enfant(request, id_enfant):

    enfant = get_object_or_404(Enfant, id=id_enfant)

    

    if not hasattr(request.user, 'parent') or enfant.parent != request.user.parent:

        from django.http import HttpResponseForbidden

        return HttpResponseForbidden("Vous n'avez pas l'autorisation de modifier ce profil.")

        

    parent = request.user.parent

        

    if request.method == "POST":

        from .forms import EditEnfantForm

        form = EditEnfantForm(request.POST, instance=enfant)

        if form.is_valid():

            parent.numero_whatsapp = form.cleaned_data['numero_whatsapp']

            parent.save()

            form.save()

            from django.contrib import messages

            messages.success(request, f"Le profil de {enfant.prenom} a été mis à jour.")

            return redirect("profil_eleve", type_eleve='enfant', id_eleve=enfant.id)

    else:

        # Pré-remplir les champs texte libre (avec compatibilité anciens codes prédéfinis)
        from .choices import ObjectifMotivation
        obj_map = dict(ObjectifMotivation.CHOICES)
        initial = {'numero_whatsapp': parent.numero_whatsapp}
        obj_text = enfant.objectif_principal

        if obj_text and "DIFFICULTÉS:" in obj_text:
            parts = obj_text.split("DIFFICULTÉS:")
            obj_str = parts[0].replace("OBJECTIFS:", "").strip()
            diff_str = parts[1].strip()
            if obj_str:
                raw_objs = [o.strip() for o in obj_str.split(',') if o.strip()]
                if all(o in obj_map for o in raw_objs):
                    obj_str = ", ".join(obj_map[o] for o in raw_objs)
            initial['objectifs_motivations'] = obj_str
            initial['difficultes_predefinies'] = diff_str
        elif obj_text:
            initial['objectifs_motivations'] = obj_text

        

        from .forms import EditEnfantForm

        form = EditEnfantForm(instance=enfant, initial=initial)

        

    return render(request, "core/edit_enfant.html", {

        "form": form,

        "enfant": enfant

    })







# ==========================================
# ESPACE DE SUIVI PÉDAGOGIQUE & SIMULATEUR
# ==========================================

@login_required
def simulateur_suivi(request):
    """
    Espace d'entraînement et simulateur de suivi pédagogique pour les professeurs.
    Permet de tester la création d'un bilan de séance et d'observer l'évolution du taux de maîtrise
    en conditions réelles avec un élève fictif sans impacter la base de données de production.
    """
    try:
        profile = request.user.profile
    except Exception:
        return redirect("home")

    if profile.role != Profile.ROLE_PROF:
        return redirect("home")

    try:
        teacher = request.user.teacher_profile
    except Exception:
        return redirect("prof_create_profile")

    return render(request, "core/simulateur_suivi.html", {
        "teacher": teacher,
        "prof_nom": f"{teacher.prenom} {teacher.nom}".strip(),
    })


@login_required
def suivi_engagement(request, engagement_id):

    from django.http import Http404

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    is_parent_apprenant = engagement.parent_apprenant == request.user

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    if not (is_parent_apprenant or is_prof):

        raise Http404("Accès refusé.")


    # Calcul des statistiques sur les notions
    from .models import NotionSeance
    notions_raw = NotionSeance.objects.filter(seance__engagement=engagement).order_by('seance__date_seance', 'id')
    
    notions_dict = {}
    for n in notions_raw:
        key = n.nom_notion.strip().lower()
        notions_dict[key] = {
            'nom_original': n.nom_notion.strip(),
            'score': n.score
        }

    notions_maitrisees = []
    notions_en_cours = []
    notions_a_renforcer = []
    
    for key, data in notions_dict.items():
        if data['score'] == 3:
            notions_maitrisees.append(data)
        elif data['score'] == 2:
            notions_en_cours.append(data)
        else:
            notions_a_renforcer.append(data)
            
    # Trier les listes alphabétiquement
    notions_maitrisees.sort(key=lambda x: x['nom_original'])
    notions_en_cours.sort(key=lambda x: x['nom_original'])
    notions_a_renforcer.sort(key=lambda x: x['nom_original'])

    total_notions = len(notions_dict)
    nb_seances_total = engagement.seances.count()
        

    seances = engagement.seances.prefetch_related('notions').order_by('-date_seance')[:5]

    

    return render(request, "core/suivi_engagement.html", {

        "engagement": engagement,

        "seances": seances,

        "is_parent_apprenant": is_parent_apprenant,

        "is_prof": is_prof,
        
        "total_notions": total_notions,
        "nb_seances_total": nb_seances_total,
        "notions_maitrisees": notions_maitrisees,
        "notions_en_cours": notions_en_cours,
        "notions_a_renforcer": notions_a_renforcer,

    })



@login_required

def toutes_seances(request, engagement_id):

    from django.http import Http404

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    is_parent_apprenant = engagement.parent_apprenant == request.user

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    is_apprenant = hasattr(request.user, 'apprenant') and engagement.parent_apprenant == request.user # L'apprenant est l'utilisateur lié à l'engagement

    

    if not (is_parent_apprenant or is_prof or is_apprenant):

        raise Http404("Accès refusé.")

        

    seances = engagement.seances.prefetch_related('notions').order_by('-date_seance')

    

    mois = request.GET.get('mois')

    taux = request.GET.get('taux')

    

    if mois:

        try:

            from datetime import datetime

            mois_date = datetime.strptime(mois, "%Y-%m").date()

            seances = seances.filter(mois_index=mois_date)

        except ValueError:

            pass

            

    if taux == 'faible':

        seances = seances.filter(taux_maitrise_seance__lt=40)

    elif taux == 'moyen':

        seances = seances.filter(taux_maitrise_seance__gte=40, taux_maitrise_seance__lte=80)

    elif taux == 'excellent':

        seances = seances.filter(taux_maitrise_seance__gt=80)

        

    return render(request, "core/toutes_seances.html", {

        "engagement": engagement,

        "seances": seances,

    })



@login_required

def api_ajouter_seance(request, engagement_id):

    from .models import Seance, NotionSeance

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

        

    engagement = get_object_or_404(Engagement, id=engagement_id)

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    

    if not is_prof:

        return JsonResponse({"error": "Accès refusé. Seul le professeur peut ajouter une séance."}, status=403)

        

    try:

        from datetime import datetime

        date_seance_str = request.POST.get('date_seance')

        date_seance = datetime.strptime(date_seance_str, "%Y-%m-%d").date()

        

        # Vérification : 1 seule séance par jour

        if Seance.objects.filter(engagement=engagement, date_seance=date_seance).exists():

            return JsonResponse({"error": f"Vous avez déjà enregistré une séance pour la date du {date_seance.strftime('%d/%m/%Y')}."}, status=400)

            

        objectifs = request.POST.get('objectifs')

        difficultes_presentes = request.POST.get('difficultes_presentes') == 'oui'

        difficultes_rencontrees = request.POST.get('difficultes_rencontrees', '')

        taches_domicile = request.POST.get('taches_domicile', '')

        

        import json

        notions_data = request.POST.get('notions_json')

        if not notions_data:

            return JsonResponse({"error": "Aucune notion trouvée."}, status=400)

            

        notions = json.loads(notions_data)

        if len(notions) == 0:

            return JsonResponse({"error": "Au moins une notion est requise."}, status=400)

            

        total_points_obtenus = sum(int(n.get('score', 0)) for n in notions)

        total_points_max = len(notions) * 3

        taux_maitrise = (total_points_obtenus / total_points_max) * 100 if total_points_max > 0 else 0

        

        from decimal import Decimal

        

        seance = Seance.objects.create(

            engagement=engagement,

            date_seance=date_seance,

            objectifs=objectifs,

            difficultes_presentes=difficultes_presentes,

            difficultes_rencontrees=difficultes_rencontrees,

            taches_domicile=taches_domicile,

            total_points_obtenus=Decimal(str(total_points_obtenus)),

            total_points_max=Decimal(str(total_points_max)),

            taux_maitrise_seance=Decimal(str(round(taux_maitrise, 1))),

            mois_index=date_seance.replace(day=1)

        )

        

        for n in notions:

            NotionSeance.objects.create(

                seance=seance,

                nom_notion=n.get('nom'),

                score=int(n.get('score', 0))

            )

            

        if engagement.total_points_obtenus_matiere is None:

            engagement.total_points_obtenus_matiere = Decimal('0')

        if engagement.total_points_max_matiere is None:

            engagement.total_points_max_matiere = Decimal('0')

            

        engagement.total_points_obtenus_matiere += Decimal(str(total_points_obtenus))

        engagement.total_points_max_matiere += Decimal(str(total_points_max))

        

        if engagement.total_points_max_matiere > 0:

            engagement.taux_global_matiere = (engagement.total_points_obtenus_matiere / engagement.total_points_max_matiere) * 100

        

        engagement.save()

        try:
            import threading
            from .utils_emails import send_bilan_seance_email
            threading.Thread(target=send_bilan_seance_email, args=(seance.id,), daemon=True).start()
        except Exception:
            pass

        return JsonResponse({"success": True, "message": "Séance ajoutée avec succès."})

        

    except Exception as e:

        return JsonResponse({"error": str(e)}, status=400)


@login_required
def detail_bilan_seance(request, seance_id):
    """
    Page dédiée de consultation d'un bilan de séance (notamment depuis le lien email parent).
    Reprend toutes les informations du support de suivi pédagogique.
    """
    from django.http import Http404
    from .models import Seance

    seance = get_object_or_404(
        Seance.objects.select_related(
            "engagement",
            "engagement__professeur",
            "engagement__parent_apprenant",
        ).prefetch_related("notions", "engagement__enfants_concernes"),
        id=seance_id,
    )
    engagement = seance.engagement

    is_prof = hasattr(request.user, "teacher_profile") and engagement.professeur == request.user.teacher_profile
    is_parent_apprenant = engagement.parent_apprenant == request.user
    is_admin = request.user.is_superuser or request.user.is_staff

    if not (is_prof or is_parent_apprenant or is_admin):
        raise Http404("Accès non autorisé à ce bilan de séance.")

    notions = list(seance.notions.all())
    enfant = engagement.enfants_concernes.first()
    eleve_nom = enfant.prenom if enfant else (engagement.parent_apprenant.first_name or "l'élève")

    return render(request, "core/detail_bilan_seance.html", {
        "seance": seance,
        "engagement": engagement,
        "notions": notions,
        "eleve_nom": eleve_nom,
        "is_prof": is_prof,
        "is_parent_apprenant": is_parent_apprenant,
    })


@login_required
def api_partager_bilan_seance(request, seance_id):
    """Permet au parent/apprenant de partager un bilan de séance par e-mail (max 10/séance, valable 30j)."""
    import datetime
    import json
    import secrets
    from django.core.exceptions import ValidationError
    from django.core.validators import validate_email
    from django.utils import timezone
    from .models import PartageBilanSeance, Seance
    from .utils_emails import send_bilan_seance_partage_email

    if request.method != "POST":
        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

    seance = get_object_or_404(
        Seance.objects.select_related("engagement", "engagement__professeur", "engagement__parent_apprenant")
        .prefetch_related("engagement__enfants_concernes"),
        id=seance_id,
    )
    if seance.engagement.parent_apprenant != request.user:
        return JsonResponse({"error": "Accès refusé."}, status=403)

    if PartageBilanSeance.objects.filter(seance=seance).count() >= 10:
        return JsonResponse(
            {"error": "Vous avez atteint la limite de 10 partages pour cette séance."},
            status=400,
        )

    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Requête invalide."}, status=400)

    email = (data.get("email") or "").strip()
    commentaire = (data.get("commentaire") or "").strip()[:1000]

    try:
        validate_email(email)
    except ValidationError:
        return JsonResponse({"error": "Veuillez renseigner une adresse e-mail valide."}, status=400)

    token = secrets.token_urlsafe(32)
    partage = PartageBilanSeance.objects.create(
        seance=seance,
        partage_par=request.user,
        email_destinataire=email,
        commentaire=commentaire,
        token=token,
        date_expiration=timezone.now() + datetime.timedelta(days=30),
    )

    email_envoye = send_bilan_seance_partage_email(partage)
    if not email_envoye:
        partage.delete()
        return JsonResponse(
            {"error": "L'envoi de l'e-mail a échoué. Veuillez réessayer."},
            status=500,
        )

    return JsonResponse({
        "success": True,
        "message": f"Le bilan a bien été partagé à {email}.",
    })


def bilan_seance_partage(request, token):
    """Page publique en lecture seule pour consulter un bilan de séance partagé via token."""
    from django.db.models import F
    from django.utils import timezone
    from .models import PartageBilanSeance

    partage = get_object_or_404(
        PartageBilanSeance.objects.select_related(
            "seance",
            "seance__engagement",
            "seance__engagement__professeur",
            "seance__engagement__parent_apprenant",
            "partage_par",
        ).prefetch_related("seance__notions", "seance__engagement__enfants_concernes"),
        token=token,
    )

    if partage.est_expire:
        return render(request, "core/detail_bilan_seance.html", {
            "partage_expire": True,
            "is_shared_view": True,
        })

    PartageBilanSeance.objects.filter(pk=partage.pk).update(
        nb_consultations=F("nb_consultations") + 1,
        derniere_consultation=timezone.now(),
    )

    seance = partage.seance
    engagement = seance.engagement
    notions = list(seance.notions.all())
    enfant = engagement.enfants_concernes.first()
    eleve_nom = enfant.prenom if enfant else (engagement.parent_apprenant.first_name or "l'élève")
    partageur_nom = (
        partage.partage_par.get_full_name().strip()
        or partage.partage_par.first_name
        or "Un parent"
    )

    return render(request, "core/detail_bilan_seance.html", {
        "seance": seance,
        "engagement": engagement,
        "notions": notions,
        "eleve_nom": eleve_nom,
        "is_prof": False,
        "is_parent_apprenant": False,
        "is_shared_view": True,
        "partage": partage,
        "partageur_nom": partageur_nom,
    })



@login_required

def api_valider_seance(request, seance_id):

    from .models import Seance

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

        

    seance = get_object_or_404(Seance, id=seance_id)

    if seance.engagement.parent_apprenant != request.user:

        return JsonResponse({"error": "Accès refusé. Seul le parent/apprenant peut valider."}, status=403)

        

    seance.validee = True

    seance.save()

    try:
        from .services_fiabilite import attribuer_points_journal
        attribuer_points_journal(seance)
    except Exception:
        pass

    return JsonResponse({"success": True})





import json

from django.db.models import F



def api_track_teacher_views(request):

    """

    Endpoint pour incrémenter le nombre d'apparitions (vues) des professeurs

    lorsque leur carte entre réellement dans le champ visuel sur la page de recherche.

    """

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

        

    # Ignorer les comptes de test

    if request.user.is_authenticated and getattr(settings, 'TEST_ACCOUNT_EMAILS', []) and request.user.email in settings.TEST_ACCOUNT_EMAILS:

        return JsonResponse({"success": True, "tracked": 0, "ignored": True})

        

    try:

        data = json.loads(request.body)

        prof_ids = data.get('prof_ids', [])

        

        if prof_ids and isinstance(prof_ids, list):

            # Ne garder que les entiers valides

            valid_ids = [int(pid) for pid in prof_ids if str(pid).isdigit()]

            if valid_ids:

                from .models import TeacherProfile

                TeacherProfile.objects.filter(id__in=valid_ids).update(

                    nombre_apparitions_recherche=F('nombre_apparitions_recherche') + 1,

                    nombre_apparitions_mois=F('nombre_apparitions_mois') + 1

                )

                return JsonResponse({"success": True, "tracked": len(valid_ids)})

                

        return JsonResponse({"success": False, "error": "Données invalides."})

    except Exception as e:

        return JsonResponse({"error": str(e)}, status=400)





@login_required

def toggle_favori(request, prof_id):

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

    

    prof = get_object_or_404(TeacherProfile, id=prof_id)

    if request.user in prof.parents_favoris.all():

        prof.parents_favoris.remove(request.user)

        is_favorite = False

    else:

        prof.parents_favoris.add(request.user)

        is_favorite = True

        # Incrémenter le compteur historique (ne décrémente jamais)

        prof.total_favoris_historique += 1

        prof.save(update_fields=['total_favoris_historique'])

        

    return JsonResponse({"success": True, "is_favorite": is_favorite})



@login_required

def masquer_engagement(request, eng_id):

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

        

    engagement = get_object_or_404(Engagement, id=eng_id)

    if engagement.parent_apprenant != request.user:

        return JsonResponse({"error": "Accès refusé."}, status=403)

        

    try:
        import json
        data = json.loads(request.body)
        action = data.get("action", "masquer")
    except:
        action = "masquer"

    if action == "demasquer":
        engagement.masque_par_parent = False
        engagement.masque_pour_parent = False
    else:
        engagement.masque_par_parent = True
        engagement.masque_pour_parent = True

    engagement.save()

    return JsonResponse({"success": True})



@login_required

def masquer_engagement_prof(request, eng_id):

    if request.method != "POST":

        return JsonResponse({"error": "Méthode non autorisée."}, status=405)

        

    engagement = get_object_or_404(Engagement, id=eng_id)

    if not hasattr(request.user, 'teacher_profile') or engagement.professeur != request.user.teacher_profile:

        return JsonResponse({"error": "Accès refusé."}, status=403)

        

    try:
        import json
        data = json.loads(request.body)
        action = data.get("action", "masquer")
    except:
        action = "masquer"

    if action == "demasquer":
        engagement.masque_pour_professeur = False
    else:
        engagement.masque_pour_professeur = True

    engagement.save()

    return JsonResponse({"success": True})





@login_required

def api_toggle_essai(request):

    """Bascule l'activation de l'essai gratuit pour le professeur connecté."""

    try:

        teacher = request.user.teacher_profile

    except TeacherProfile.DoesNotExist:

        return JsonResponse({'success': False, 'error': 'Accès réservé aux professeurs.'}, status=403)



    if request.method == 'POST':

        teacher.essai_gratuit_actif = not teacher.essai_gratuit_actif

        teacher.save()

        return JsonResponse({

            'success': True,

            'actif': teacher.essai_gratuit_actif,

            'message': 'Statut de l\'essai gratuit mis à jour.'

        })

    

    return JsonResponse({'success': False, 'error': 'Méthode non autorisée.'}, status=405)





@login_required

def api_engagement_details(request, engagement_id):

    """API pour récupérer les détails complets d'un engagement (pour les modaux)."""

    engagement = get_object_or_404(

        Engagement.objects.select_related(

            'professeur', 'parent_apprenant', 'parent_apprenant__apprenant', 'parent_apprenant__profile'

        ).prefetch_related('enfants_concernes'), 

        id=engagement_id

    )

    

    # Sécurité: Seuls les acteurs de l'engagement peuvent voir les détails

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    is_client = engagement.parent_apprenant == request.user

    

    if not (is_prof or is_client):

        return JsonResponse({'error': 'Accès refusé'}, status=403)

        

    data = {

        'id': engagement.id,

        'matiere': engagement.matiere,

        'classe': engagement.get_classe_display(),

        'mode': engagement.mode_de_cours_label,

        'mode_raw': engagement.mode_de_cours,

        'lieu': engagement.get_localisation_display,

        'indications_geographiques': engagement.indications_geographiques,

        'budget': str(engagement.budget_convenu) if engagement.budget_convenu else None,

        'frequence': engagement.get_frequence_hebdomadaire_display(),

        'duree': engagement.get_duree_seance_display(),

        'duree_mois': engagement.duree_mois,

        'date_debut': engagement.date_debut.strftime("%d/%m/%Y") if engagement.date_debut else None,

        'status': engagement.statut_general,

        'type': engagement.type_engagement,

        'type_label': engagement.get_type_engagement_display(),

        'plateforme': engagement.plateforme_visio_preferee,

        # IDs for conversion logic

        'teacher_id': engagement.professeur.id,

        'teacher_name': f"{engagement.professeur.prenom} {engagement.professeur.nom}",

        'student_id': engagement.enfants_concernes.first().id if engagement.enfants_concernes.exists() else (engagement.parent_apprenant.apprenant.id if hasattr(engagement.parent_apprenant, 'apprenant') else None),

        'student_name': engagement.enfants_concernes.first().prenom if engagement.enfants_concernes.exists() else (engagement.parent_apprenant.apprenant.nom if hasattr(engagement.parent_apprenant, 'apprenant') else "Moi-même"),

        # Essai specific fields

        'date_essai': timezone.localtime(engagement.date_heure_essai).strftime("%d/%m/%Y") if engagement.date_heure_essai else None,

        'heure_debut': timezone.localtime(engagement.date_heure_essai).strftime("%H:%M") if engagement.date_heure_essai else None,

        'heure_fin': timezone.localtime(engagement.date_heure_fin_essai).strftime("%H:%M") if engagement.date_heure_fin_essai else None,

        'description_essai': engagement.description_essai,

        'client_role': engagement.parent_apprenant.profile.role if hasattr(engagement.parent_apprenant, 'profile') else 'PARENT',

    }

    

    return JsonResponse({'success': True, 'engagement': data})



@login_required

@require_http_methods(["POST"])

def api_fictional_payment(request):

    """API de paiement fictif interne pour les tests."""

    import json

    from .choices import TypeAbonnement

    from .models import Conversation, Abonnement

    

    try:

        data = json.loads(request.body)

        conversation_id = data.get('conversation_id')

        payment_type = data.get('payment_type') # 'standard' ou 'premium'

        

        if payment_type == 'standard':

            if not conversation_id:

                return JsonResponse({'error': 'ID de conversation requis'}, status=400)

            

            conversation = get_object_or_404(Conversation, id=conversation_id)

            if request.user not in conversation.participants.all():

                return JsonResponse({'error': 'Accès non autorisé'}, status=403)

                

            eng = conversation.engagement_actif

            if not eng:

                return JsonResponse({'error': 'Aucun engagement actif pour cette conversation'}, status=400)

                

            eng.paiement_effectue = True

            eng.save()

            return JsonResponse({'status': 'success', 'message': 'Paiement standard effectué (fictif)'})

            

        elif payment_type == 'premium':

            # Upgrade vers premium pour le mois en cours

            from datetime import timedelta

            abonnement = request.user.abonnements.first()

            if not abonnement:

                abonnement = Abonnement.objects.create(user=request.user)

            

            abonnement.type_abonnement = TypeAbonnement.ACCESS_PREMIUM

            abonnement.date_debut = timezone.now().date()

            abonnement.date_fin = timezone.now().date() + timedelta(days=30)

            abonnement.save()

            return JsonResponse({'status': 'success', 'message': 'Passage au plan Premium effectué (fictif)'})

            

        else:

            return JsonResponse({'error': 'Type de paiement invalide'}, status=400)

            

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)





@login_required

@require_http_methods(["POST"])

def api_archive_conversation(request, conversation_id):

    """Archive ou désarchive une conversation pour l'utilisateur courant."""

    from .models import Conversation

    conversation = get_object_or_404(Conversation, id=conversation_id)

    if request.user not in conversation.participants.all():

        return JsonResponse({'error': 'Non autorisé'}, status=403)

        

    if request.user in conversation.archivee_par.all():

        conversation.archivee_par.remove(request.user)

        is_archived = False

    else:

        conversation.archivee_par.add(request.user)

        is_archived = True

        

    return JsonResponse({'success': True, 'archivee': is_archived})





@login_required

@require_http_methods(["POST"])

def api_delete_conversation(request, conversation_id):

    """Soft-delete : masque la conversation pour l'utilisateur courant."""

    from .models import Conversation

    conversation = get_object_or_404(Conversation, id=conversation_id)

    if request.user not in conversation.participants.all():

        return JsonResponse({'error': 'Non autorisé'}, status=403)

    conversation.masquee_par.add(request.user)

    return JsonResponse({'success': True})





@login_required

@require_http_methods(["GET"])

def api_ping(request):

    """

    Endpoint léger appelé toutes les X secondes par le front-end

    pour vérifier s'il y a des mises à jour d'engagements ou de messages.

    """

    import datetime

    

    last_check_str = request.GET.get('last_check')

    has_updates = False

    

    if last_check_str:

        try:

            last_check = datetime.datetime.fromtimestamp(int(last_check_str) / 1000.0, tz=datetime.timezone.utc)

            

            # Vérifier les nouveaux messages non lus

            if Message.objects.filter(destinataire=request.user, lu=False, date_envoi__gt=last_check).exists():

                has_updates = True

            

            # Vérifier les mises à jour d'engagement

            if not has_updates:

                user_engs = Engagement.objects.filter(

                    Q(professeur__user=request.user) | Q(parent_apprenant=request.user)

                )

                if user_engs.filter(date_mise_a_jour__gt=last_check).exists():

                    has_updates = True

        except Exception:

            pass

            

    return JsonResponse({'has_updates': has_updates})







@login_required

def api_toggle_essai(request):

    """Bascule l'activation de l'essai gratuit pour le professeur connecté."""

    try:

        teacher = request.user.teacher_profile

    except TeacherProfile.DoesNotExist:

        return JsonResponse({'success': False, 'error': 'Accès réservé aux professeurs.'}, status=403)



    if request.method == 'POST':

        teacher.essai_gratuit_actif = not teacher.essai_gratuit_actif

        teacher.save()

        return JsonResponse({

            'success': True,

            'actif': teacher.essai_gratuit_actif,

            'message': 'Statut de l\'essai gratuit mis à jour.'

        })

    

    return JsonResponse({'success': False, 'error': 'Méthode non autorisée.'}, status=405)









@login_required

@require_http_methods(["POST"])

def api_mark_welcome_seen(request):

    try:

        request.user.profile.a_vu_popup_bienvenue = True

        request.user.profile.save(update_fields=['a_vu_popup_bienvenue'])

        return JsonResponse({'success': True})

    except Exception as e:

        return JsonResponse({'success': False, 'error': str(e)})





@login_required

@require_http_methods(["POST"])

def dismiss_announcement(request, pk):

    try:

        from .models import ProfessorAnnouncement

        announcement = ProfessorAnnouncement.objects.get(pk=pk, is_active=True)

        announcement.dismissed_by.add(request.user)

        return JsonResponse({'status': 'success'})

    except Exception as e:

        return JsonResponse({'status': 'error', 'message': str(e)}, status=400)





from django.contrib.admin.views.decorators import staff_member_required

from django.contrib import messages

from .forms import AnnouncementForm



@staff_member_required

def create_announcement(request):

    from .models import ProfessorAnnouncement

    if request.method == 'POST':

        form = AnnouncementForm(request.POST)

        if form.is_valid():

            announcement = form.save(commit=False)

            if announcement.is_active:

                # Désactiver TOUTES les annonces précédentes actives

                ProfessorAnnouncement.objects.filter(is_active=True).update(is_active=False)

            announcement.save()

            messages.success(request, "L'annonce a été publiée avec succès !")

            return redirect('create_announcement')

    else:

        form = AnnouncementForm()



    return render(request, 'core/admin_create_announcement.html', {'form': form})



# --- Intégration FedaPay ---



@login_required

def payer_engagement(request, engagement_id):

    """Vue pour initialiser le paiement et rediriger vers FedaPay."""

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    # Vérifications de sécurité

    if request.user != engagement.parent_apprenant:

        from django.http import HttpResponseForbidden

        return HttpResponseForbidden("Vous n'êtes pas autorisé à payer cet engagement.")

    if engagement.paiement_effectue:

        messages.info(request, "Ce paiement a déjà été effectué.")

        if engagement.conversation:

            return redirect('conversation_detail', conversation_id=engagement.conversation.id)

        return redirect('parent_dashboard')



    from .services import initier_paiement_engagement

    from django.urls import reverse

    

    # Construction de l'URL de callback (retour utilisateur / webhook interne)

    callback_url = request.build_absolute_uri(reverse('fedapay_callback'))

    

    try:

        payment_url = initier_paiement_engagement(engagement, request.user, callback_url)

        return redirect(payment_url)

    except Exception as e:

        print(f"ðŸ”´ ERREUR FEDAPAY : {str(e)}")

        # On relève l'erreur pour qu'elle s'affiche en gros sur votre écran (DEBUG=True)

        raise e





import json

from django.views.decorators.csrf import csrf_exempt



@csrf_exempt

def fedapay_callback(request):

    """

    Webhook / Callback pour recevoir le statut de la transaction FedaPay.

    """

    status = request.GET.get('status')

    transaction_id = request.GET.get('id')

    

    if not transaction_id:

        try:

            payload = json.loads(request.body)

            transaction_id = payload.get('entity', {}).get('id')

            status = payload.get('entity', {}).get('status')

        except:

            pass



    if transaction_id and status:

        from .models import TransactionFedaPay

        try:

            local_txn = TransactionFedaPay.objects.get(transaction_id=str(transaction_id))

            local_txn.statut = status

            

            if status == 'approved':

                import django.utils.timezone as timezone

                local_txn.date_validation = timezone.now()

                # Débloquer la messagerie

                engagement = local_txn.engagement

                engagement.paiement_effectue = True

                engagement.save()

            

            local_txn.save()

            

            # Si c'est une requête GET, on redirige l'utilisateur

            if request.method == 'GET':

                if status == 'approved':

                    return redirect('paiement_succes', engagement_id=local_txn.engagement.id)

                else:

                    return redirect('paiement_echec', engagement_id=local_txn.engagement.id)

                    

        except TransactionFedaPay.DoesNotExist:

            pass



    return JsonResponse({'status': 'ok'})



@login_required

def paiement_succes(request, engagement_id):

    engagement = get_object_or_404(Engagement, id=engagement_id)

    return render(request, 'core/paiement_succes.html', {'engagement': engagement})



@login_required

def paiement_echec(request, engagement_id):

    engagement = get_object_or_404(Engagement, id=engagement_id)

    return render(request, 'core/paiement_echec.html', {'engagement': engagement})



@login_required

def payer_premium(request):

    """Vue pour initialiser le paiement Premium et rediriger vers FedaPay."""

    from .services import initier_paiement_abonnement

    from django.urls import reverse

    

    callback_url = request.build_absolute_uri(reverse('fedapay_premium_callback'))

    

    try:

        payment_url = initier_paiement_abonnement(request.user, callback_url)

        return redirect(payment_url)

    except Exception as e:

        messages.error(request, f"Erreur lors de l'initialisation du paiement : {str(e)}")

        return redirect('gestion_plan')



@csrf_exempt

def fedapay_premium_callback(request):

    """Webhook / Callback pour l'abonnement Premium FedaPay."""

    status = request.GET.get('status')

    transaction_id = request.GET.get('id')

    

    if not transaction_id:

        try:

            payload = json.loads(request.body)

            transaction_id = payload.get('entity', {}).get('id')

            status = payload.get('entity', {}).get('status')

        except:

            pass



    if transaction_id and status:

        from .models import TransactionFedaPay

        try:

            local_txn = TransactionFedaPay.objects.get(transaction_id=str(transaction_id), type_transaction='ABONNEMENT')

            local_txn.statut = status

            

            if status == 'approved' and not local_txn.date_validation:

                import django.utils.timezone as timezone

                local_txn.date_validation = timezone.now()

                # Mettre à jour l'abonnement de l'utilisateur

                from .choices import TypeAbonnement

                abonnement = local_txn.user.abonnements.order_by('-id').first()

                if abonnement:

                    abonnement.type_abonnement = TypeAbonnement.ACCESS_PREMIUM

                    abonnement.date_debut = timezone.now().date()

                    from datetime import timedelta

                    abonnement.date_fin = timezone.now().date() + timedelta(days=30)

                    abonnement.save()

            

            local_txn.save()

            

            if request.method == 'GET':

                if status == 'approved':

                    messages.success(request, "Votre abonnement Access+ Premium a été activé avec succès !")

                else:

                    messages.error(request, "Le paiement de votre abonnement a échoué ou a été annulé.")

                return redirect('gestion_plan')

                

        except TransactionFedaPay.DoesNotExist:

            pass



    return JsonResponse({'status': 'ok'})



# --- NOUVEAUX ENDPOINTS : EVALUATION ET CONSENTEMENT MUTUEL ---

from django.views.decorators.http import require_POST



@login_required

@require_POST

def api_rate_professeur(request, engagement_id):

    import json

    from .models import Evaluation

    try:

        engagement = Engagement.objects.get(id=engagement_id)

        if engagement.parent_apprenant != request.user:

            return JsonResponse({'error': 'Accès refusé. Vous n\'êtes pas autorisé à évaluer ce professeur.'}, status=403)

            

        data = json.loads(request.body)

        note = int(data.get('note', 0))

        commentaire = data.get('commentaire', '').strip()

        

        if note < 1 or note > 5:

            return JsonResponse({'error': 'La note doit être comprise entre 1 et 5.'}, status=400)

            

        # Vérifier si une évaluation existe déjà pour ce couple parent/professeur

        evaluation, created = Evaluation.objects.update_or_create(

            parent_evaluateur=request.user,

            professeur_evalue=engagement.professeur,

            defaults={

                'engagement_lie': engagement,

                'note': note,

                'commentaire': commentaire

            }

        )

        if created:
            try:
                from .services_fiabilite import attribuer_points_avis
                attribuer_points_avis(evaluation)
            except Exception:
                pass

        return JsonResponse({

            'success': True, 

            'message': 'Évaluation enregistrée avec succès.' if created else 'Évaluation mise à jour avec succès.',

            'note': note

        })

    except Exception as e:

        return JsonResponse({'error': str(e)}, status=500)



@login_required

@require_POST

def api_demander_annulation(request, engagement_id):

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    # Vérification des droits

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    is_parent = engagement.parent_apprenant == request.user

    

    if not (is_prof or is_parent):

        return JsonResponse({'error': 'Accès refusé.'}, status=403)

        

    if engagement.statut_general == StatutGeneral.ANNULE:

        return JsonResponse({'error': 'Cet engagement est déjà annulé.'}, status=400)

        

    if engagement.annulation_initiee_par is None:

        # 1. Initiation

        engagement.annulation_initiee_par = request.user

        engagement.save()

        return JsonResponse({'success': True, 'action': 'initiated', 'message': 'Demande d\'annulation envoyée. En attente de confirmation de l\'autre partie.'})

    elif engagement.annulation_initiee_par != request.user:

        # 2. Confirmation par l'autre partie

        engagement.annulation_confirmee = True

        engagement.statut_general = StatutGeneral.ANNULE

        engagement.save()

        return JsonResponse({'success': True, 'action': 'confirmed', 'message': 'Annulation confirmée. L\'engagement est maintenant annulé.'})

    else:

        return JsonResponse({'error': 'Vous avez déjà initié cette demande.'}, status=400)



@login_required

@require_POST

def api_demander_cloture(request, engagement_id):

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    is_prof = hasattr(request.user, 'teacher_profile') and engagement.professeur == request.user.teacher_profile

    is_parent = engagement.parent_apprenant == request.user

    

    if not (is_prof or is_parent):

        return JsonResponse({'error': 'Accès refusé.'}, status=403)

        

    if engagement.statut_general == StatutGeneral.TERMINE:

        return JsonResponse({'error': 'Cet engagement est déjà terminé.'}, status=400)

        

    if engagement.cloture_initiee_par is None:

        # 1. Initiation

        engagement.cloture_initiee_par = request.user

        engagement.save()

        return JsonResponse({'success': True, 'action': 'initiated', 'message': 'Demande de clôture envoyée. En attente de confirmation de l\'autre partie.'})

    elif engagement.cloture_initiee_par != request.user:

        # 2. Confirmation par l'autre partie

        engagement.cloture_confirmee = True

        engagement.statut_general = StatutGeneral.TERMINE

        engagement.save()

        try:
            from .services_fiabilite import attribuer_points_engagement_termine
            attribuer_points_engagement_termine(engagement)
        except Exception:
            pass

        return JsonResponse({'success': True, 'action': 'confirmed', 'message': 'Clôture confirmée. L\'engagement est maintenant terminé.'})

    else:

        return JsonResponse({'error': 'Vous avez déjà initié cette demande.'}, status=400)



@login_required

def finalisation_engagement(request, engagement_id):

    engagement = get_object_or_404(Engagement, id=engagement_id)

    

    # Vérification des droits d'accès

    if engagement.parent_apprenant != request.user:

        return redirect('home')

        

    if engagement.statut_general in [StatutGeneral.FINALISE, StatutGeneral.ENGAGEMENT_FINALISE]:

        return redirect('parent_dashboard')

        

    if request.method == "POST":

        engagement.matiere = request.POST.get('matiere', engagement.matiere)

        engagement.classe = request.POST.get('classe', engagement.classe)

        engagement.mode_de_cours = request.POST.get('mode_de_cours', engagement.mode_de_cours)

        

        if engagement.mode_de_cours == 'en_ligne':

            engagement.plateforme_visio_preferee = request.POST.get('localisation_plateforme', engagement.plateforme_visio_preferee)

        else:

            engagement.localisation_option = request.POST.get('localisation_plateforme', engagement.localisation_option)

            

        engagement.frequence_hebdomadaire = request.POST.get('frequence_hebdomadaire', engagement.frequence_hebdomadaire)

        engagement.duree_seance = request.POST.get('duree_seance', engagement.duree_seance)

        

        duree_mois = request.POST.get('duree_mois')

        if duree_mois and duree_mois.isdigit():

            engagement.duree_mois = int(duree_mois)

            

        date_debut_str = request.POST.get('date_debut')

        if date_debut_str:

            from django.utils.dateparse import parse_date

            parsed = parse_date(date_debut_str)

            if parsed:

                engagement.date_debut = parsed

                

        enfant_id = request.POST.get('enfant_id')

        if enfant_id and str(enfant_id).isdigit():

            from .models import Enfant

            try:

                enfant = Enfant.objects.get(id=int(enfant_id))

                if hasattr(request.user, 'parent') and enfant.parent == request.user.parent:

                    engagement.enfants_concernes.clear()

                    engagement.enfants_concernes.add(enfant)

            except Enfant.DoesNotExist:

                pass

                

        # Enregistrement standard en repli si soumission POST directe
        engagement.statut_general = StatutGeneral.FINALISE
        engagement.type_engagement = EngagementType.NORMAL
        engagement.save()
        get_or_create_engagement_conversation(engagement)
        return redirect('parent_dashboard')

    parent_phone = ""
    if hasattr(request.user, 'profile') and request.user.profile.telephone:
        parent_phone = request.user.profile.telephone
    elif hasattr(request.user, 'parent') and request.user.parent.numero_whatsapp:
        parent_phone = request.user.parent.numero_whatsapp

    # Nettoyage pour affichage dans l'input (sans l'indicatif +229 qui est pré-affiché)
    parent_phone_display = str(parent_phone).strip()
    if parent_phone_display.startswith("+229"):
        parent_phone_display = parent_phone_display[4:]
    elif parent_phone_display.startswith("229") and len(parent_phone_display) > 8:
        parent_phone_display = parent_phone_display[3:]

    context = {
        'engagement': engagement,
        'professeur': engagement.professeur,
        'enfants': request.user.parent.enfants.all() if hasattr(request.user, 'parent') else [],
        'sebpay_amount': getattr(settings, 'SEBPAY_AMOUNT', 30),
        'parent_phone': parent_phone_display,
        'enfant_principal': engagement.enfants_concernes.first(),
    }

    return render(request, 'core/finalisation_engagement.html', context)


# ============================================================
# --- GESTION DU PAIEMENT ACCESS+ VIA SEBPAY (MOBILE MONEY) ---
# ============================================================

def finaliser_engagement_et_activer_access_plus(engagement, user, montant=30):
    """
    Active ou renouvelle l'abonnement Access+ pour l'utilisateur,
    finalise l'engagement et crée/lie la conversation.
    """
    from .choices import TypeAbonnement, StatutGeneral, EngagementType
    from .models import Abonnement
    from datetime import timedelta
    from django.utils import timezone

    # 1. Activation ou prolongation de l'abonnement Access+ (30 jours)
    abonnement = user.abonnements.order_by('-id').first()
    if abonnement:
        abonnement.type_abonnement = TypeAbonnement.ACCESS_PREMIUM
        abonnement.date_debut = timezone.now().date()
        abonnement.date_fin = timezone.now().date() + timedelta(days=30)
        abonnement.prix = str(montant)
        abonnement.save()
    else:
        Abonnement.objects.create(
            user=user,
            type_abonnement=TypeAbonnement.ACCESS_PREMIUM,
            date_debut=timezone.now().date(),
            date_fin=timezone.now().date() + timedelta(days=30),
            prix=str(montant)
        )

    # 2. Finalisation de l'engagement
    if engagement:
        engagement.statut_general = StatutGeneral.FINALISE
        engagement.type_engagement = EngagementType.NORMAL
        engagement.paiement_effectue = True
        engagement.save()
        get_or_create_engagement_conversation(engagement)

    return engagement


@login_required
@require_POST
def api_initier_sebpay_universel(request):
    """
    Endpoint universel pour déclencher une collecte Mobile Money SebPay (Push USSD) :
    - type_transaction='ACCESS_PLUS' (Pass Access+)
    - type_transaction='ESSAI_UNITAIRE' (Réservation d'un essai unitaire)
    """
    from .services import initier_collecte_sebpay
    from django.urls import reverse
    from django.conf import settings

    type_transaction = request.POST.get('type_transaction', 'ACCESS_PLUS').strip()
    phone = request.POST.get('phone', '').strip()
    operator = request.POST.get('operator', 'mtn').strip().lower()

    if not phone:
        return JsonResponse({'success': False, 'message': "Veuillez renseigner un numéro Mobile Money."}, status=400)

    callback_url = request.build_absolute_uri(reverse('sebpay_webhook'))

    test_mode = getattr(settings, 'SEBPAY_TEST_MODE', True)
    if test_mode:
        montant = getattr(settings, 'SEBPAY_TEST_AMOUNT', 100)
    else:
        if type_transaction == 'ACCESS_PLUS':
            montant = getattr(settings, 'PRIX_PASS_ACCESS_PLUS', 2500)
        elif type_transaction == 'ESSAI_UNITAIRE':
            montant = getattr(settings, 'PRIX_ESSAI_UNITAIRE', 500)
        else:
            montant = getattr(settings, 'SEBPAY_AMOUNT', 100)

    try:
        txn_obj, response_data = initier_collecte_sebpay(
            user=request.user,
            engagement=None,
            phone=phone,
            operator=operator,
            callback_url=callback_url,
            montant=montant,
            type_transaction=type_transaction
        )
        return JsonResponse({
            'success': True,
            'external_reference': txn_obj.external_reference,
            'transaction_id': txn_obj.transaction_id,
            'montant': int(txn_obj.montant),
            'telephone': txn_obj.telephone,
            'operateur': txn_obj.operateur,
            'type_transaction': type_transaction,
            'test_mode': test_mode,
            'message': "Demande de paiement envoyée sur votre téléphone."
        })
    except Exception as e:
        logger.error(f"Erreur dans api_initier_sebpay_universel: {str(e)}", exc_info=True)
        return JsonResponse({'success': False, 'message': str(e)}, status=400)


@login_required
@require_POST
def api_initier_sebpay(request, engagement_id):
    """
    Enregistre les données de l'engagement (comme brouillon sans le finaliser)
    et déclenche la collecte SebPay (demande Mobile Money push).
    """
    from .models import Engagement, Enfant
    from .services import initier_collecte_sebpay
    from django.utils.dateparse import parse_date
    from django.urls import reverse

    engagement = get_object_or_404(Engagement, id=engagement_id)
    if engagement.parent_apprenant != request.user:
        return JsonResponse({'success': False, 'message': "Action non autorisée."}, status=403)

    # 1. Mémorisation des informations saisies (brouillon de l'engagement)
    engagement.matiere = request.POST.get('matiere', engagement.matiere)
    engagement.classe = request.POST.get('classe', engagement.classe)
    engagement.mode_de_cours = request.POST.get('mode_de_cours', engagement.mode_de_cours)

    if engagement.mode_de_cours == 'en_ligne':
        engagement.plateforme_visio_preferee = request.POST.get('localisation_plateforme', engagement.plateforme_visio_preferee)
    else:
        engagement.localisation_option = request.POST.get('localisation_plateforme', engagement.localisation_option)

    engagement.frequence_hebdomadaire = request.POST.get('frequence_hebdomadaire', engagement.frequence_hebdomadaire)
    engagement.duree_seance = request.POST.get('duree_seance', engagement.duree_seance)

    duree_mois = request.POST.get('duree_mois')
    if duree_mois and duree_mois.isdigit():
        engagement.duree_mois = int(duree_mois)

    date_debut_str = request.POST.get('date_debut')
    if date_debut_str:
        parsed = parse_date(date_debut_str)
        if parsed:
            engagement.date_debut = parsed

    enfant_id = request.POST.get('enfant_id')
    if enfant_id and str(enfant_id).isdigit():
        try:
            enfant = Enfant.objects.get(id=int(enfant_id))
            if hasattr(request.user, 'parent') and enfant.parent == request.user.parent:
                engagement.enfants_concernes.clear()
                engagement.enfants_concernes.add(enfant)
        except Enfant.DoesNotExist:
            pass

    # Sauvegarde des paramètres modifiés (statut reste inchangé : NON FINALISÉ)
    engagement.save()

    # 2. Paramètres de paiement SebPay
    phone = request.POST.get('phone', '').strip()
    operator = request.POST.get('operator', 'mtn').strip().lower()

    if not phone:
        return JsonResponse({'success': False, 'message': "Veuillez renseigner un numéro Mobile Money."}, status=400)

    callback_url = request.build_absolute_uri(reverse('sebpay_webhook'))

    try:
        txn_obj, response_data = initier_collecte_sebpay(
            user=request.user,
            engagement=engagement,
            phone=phone,
            operator=operator,
            callback_url=callback_url
        )
        return JsonResponse({
            'success': True,
            'external_reference': txn_obj.external_reference,
            'transaction_id': txn_obj.transaction_id,
            'montant': int(txn_obj.montant),
            'telephone': txn_obj.telephone,
            'operateur': txn_obj.operateur,
            'message': "Demande de paiement envoyée sur votre téléphone."
        })
    except Exception as e:
        logger.error(f"Erreur dans api_initier_sebpay pour engagement {engagement_id}: {str(e)}", exc_info=True)
        return JsonResponse({'success': False, 'message': str(e)}, status=400)


@login_required
def api_verifier_statut_sebpay(request, external_reference):
    """
    Vérifie le statut d'une transaction SebPay (appelé en boucle par la modale).
    Si approuvée, active Access+ et finalise l'engagement.
    """
    from .models import TransactionSebPay
    from .services import verifier_statut_sebpay
    from django.urls import reverse

    try:
        txn = TransactionSebPay.objects.select_related('engagement', 'user').get(external_reference=external_reference, user=request.user)
    except TransactionSebPay.DoesNotExist:
        return JsonResponse({'success': False, 'message': "Transaction introuvable."}, status=404)

    # Si encore pending et qu'on a un transaction_id, interroger l'API SebPay
    if txn.statut == 'pending' and txn.transaction_id:
        api_statut = verifier_statut_sebpay(txn.transaction_id)
        if api_statut:
            api_statut_lower = api_statut.lower()
            if api_statut_lower in ['approved', 'success', 'successful']:
                txn.statut = 'approved'
                from django.utils import timezone
                txn.date_validation = timezone.now()
                txn.save()
            elif api_statut_lower in ['rejected', 'failed', 'declined', 'canceled', 'cancelled']:
                txn.statut = 'rejected'
                txn.save()

    # Si approuvé
    if txn.statut in ['approved', 'success', 'successful']:
        enfant_prenom = ""
        suivi_url = ""
        
        if txn.type_transaction == 'ACCESS_PLUS':
            eng = finaliser_engagement_et_activer_access_plus(txn.engagement, txn.user, montant=int(txn.montant))
            if eng and eng.enfants_concernes.exists():
                enfant_prenom = eng.enfants_concernes.first().prenom
            elif hasattr(txn.user, 'parent') and txn.user.parent.enfants.exists():
                enfant_prenom = txn.user.parent.enfants.first().prenom
            suivi_url = reverse('suivi_engagement', args=[eng.id]) if eng else reverse('parent_dashboard')
            message = "Votre formule Pass Access+ est activée pour 30 jours ! 🎉"
        elif txn.type_transaction == 'ESSAI_UNITAIRE':
            eng = None
            if hasattr(txn.user, 'parent') and txn.user.parent.enfants.exists():
                enfant_prenom = txn.user.parent.enfants.first().prenom
            message = "Votre séance d'essai a été réservée avec succès ! 🎉"
        else:
            eng = None
            message = "Votre paiement a été validé avec succès !"

        return JsonResponse({
            'success': True,
            'status': 'approved',
            'type_transaction': txn.type_transaction,
            'enfant_prenom': enfant_prenom,
            'suivi_url': suivi_url,
            'message': message
        })

    # Si rejeté
    if txn.statut in ['rejected', 'failed', 'declined', 'canceled', 'cancelled']:
        msg_detail = "La transaction a été refusée ou a expiré sur votre téléphone."
        try:
            if txn.raw_response:
                raw_data = json.loads(txn.raw_response)
                detail = raw_data.get('message') or raw_data.get('reason') or raw_data.get('description')
                if detail:
                    msg_detail = f"{detail}"
        except Exception:
            pass

        return JsonResponse({
            'success': False,
            'status': 'rejected',
            'message': msg_detail
        })

    # Toujours en attente
    return JsonResponse({
        'success': True,
        'status': 'pending',
        'message': "En attente de validation sur votre téléphone..."
    })


@csrf_exempt
def sebpay_webhook(request):
    """
    Webhook SebPay : reçoit la notification finale dès qu'un paiement est validé ou échoué.
    """
    from .models import TransactionSebPay
    from .services import verifier_signature_webhook_sebpay
    import json

    body_str = request.body.decode('utf-8', errors='ignore')
    logger.info(f"--- WEBHOOK SEBPAY REÇU --- Headers: {dict(request.headers)} - Body: {body_str}")

    signature = request.headers.get('X-SebPay-Signature', '')
    if signature and not verifier_signature_webhook_sebpay(request.body, signature):
        logger.warning(f"Signature webhook SebPay invalide: {signature}")
        return JsonResponse({'error': 'Invalid signature'}, status=403)

    try:
        payload = json.loads(request.body)
    except Exception:
        logger.error(f"Erreur décodage JSON webhook SebPay: {body_str}")
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    external_ref = payload.get('external_reference')
    txn_id = payload.get('transaction_id') or payload.get('id')
    status = str(payload.get('status', '')).lower()

    if not external_ref and not txn_id:
        return JsonResponse({'error': 'Missing reference'}, status=400)

    try:
        if external_ref:
            txn = TransactionSebPay.objects.select_related('engagement', 'user').get(external_reference=external_ref)
        else:
            txn = TransactionSebPay.objects.select_related('engagement', 'user').get(transaction_id=str(txn_id))

        txn.statut = status
        txn.raw_response = json.dumps(payload)

        if status in ['approved', 'success', 'successful'] and not txn.date_validation:
            from django.utils import timezone
            txn.date_validation = timezone.now()
            if txn.type_transaction == 'ACCESS_PLUS':
                finaliser_engagement_et_activer_access_plus(txn.engagement, txn.user, montant=int(txn.montant))
            elif txn.type_transaction == 'ESSAI_UNITAIRE':
                pass

        txn.save()
        logger.info(f"Webhook SebPay traité avec succès pour txn {txn.id} (ref: {txn.external_reference}, statut: {status})")
        return JsonResponse({'status': 'ok'})

    except TransactionSebPay.DoesNotExist:
        logger.warning(f"Webhook SebPay: transaction introuvable pour ref {external_ref} ou id {txn_id}")
        return JsonResponse({'status': 'not_found'}, status=404)




def charte_essai_gratuit(request):

    """

    Affiche la page de la charte de l'essai gratuit.

    """

    return render(request, 'core/charte_essai.html')





def ressources_professeurs_view(request):

    from .models import RessourceProfesseur, FAQProfesseur, PageAnalytics

    from django.db.models import F



    # Analytics increment

    analytics, created = PageAnalytics.objects.get_or_create(page_name="Centre de Ressources")

    PageAnalytics.objects.filter(pk=analytics.pk).update(view_count=F('view_count') + 1)



    ressources = RessourceProfesseur.objects.filter(actif=True)

    faqs = FAQProfesseur.objects.filter(actif=True)

    guide_officiel = ressources.filter(est_guide_officiel=True).first()

    

    trusted_teachers = TeacherProfile.objects.filter(statut_de_validation='APPROVED').exclude(photo_de_profil='').order_by('-id')[:4]

    context = {

        'ressources': ressources,

        'faqs': faqs,

        'guide_officiel': guide_officiel,

        'trusted_teachers': trusted_teachers,
    }

    return render(request, 'core/ressources_professeurs.html', context)





# --- ADMIN DASHBOARD RESSOURCES ET FAQ ---

from django.views.decorators.csrf import csrf_exempt

from django.http import JsonResponse, HttpResponse

from django.shortcuts import render, get_object_or_404

from .models import RessourceProfesseur, FAQProfesseur



def admin_api_ressources(request):

    ressources = RessourceProfesseur.objects.all().order_by('ordre_affichage', '-date_creation')

    return render(request, 'core/admin_dashboard/partials/ressources.html', {'ressources': ressources})



def admin_api_faqs(request):

    faqs = FAQProfesseur.objects.all().order_by('ordre_affichage')

    return render(request, 'core/admin_dashboard/partials/faqs.html', {'faqs': faqs})



@csrf_exempt

def admin_api_ressources_action(request):

    if request.method == 'POST':

        action = request.POST.get('action')

        res_id = request.POST.get('id')

        

        if action == 'delete':

            RessourceProfesseur.objects.filter(id=res_id).delete()

            return JsonResponse({'success': True, 'message': 'Ressource supprimée.'})

            

        elif action == 'toggle_actif':

            res = get_object_or_404(RessourceProfesseur, id=res_id)

            res.actif = not res.actif

            res.save()

            return JsonResponse({'success': True, 'message': 'Statut modifié.'})

            

        elif action == 'save':

            titre = request.POST.get('titre', '')

            description = request.POST.get('description', '')

            lien_externe = request.POST.get('lien_externe', '')

            ordre = request.POST.get('ordre_affichage', 0)

            est_guide = request.POST.get('est_guide_officiel') == 'on'

            fichier = request.FILES.get('fichier_pdf')

            

            # Si est_guide_officiel est coché, décocher les autres

            if est_guide:

                RessourceProfesseur.objects.all().update(est_guide_officiel=False)

                

            if res_id:  # Edit

                res = get_object_or_404(RessourceProfesseur, id=res_id)

                res.titre = titre

                res.description = description

                res.lien_externe = lien_externe

                res.ordre_affichage = ordre

                res.est_guide_officiel = est_guide

                if fichier:

                    res.fichier_pdf = fichier

                res.save()

                return JsonResponse({'success': True, 'message': 'Ressource modifiée.'})

            else:  # Create

                RessourceProfesseur.objects.create(

                    titre=titre,

                    description=description,

                    lien_externe=lien_externe,

                    ordre_affichage=ordre,

                    est_guide_officiel=est_guide,

                    fichier_pdf=fichier

                )

                return JsonResponse({'success': True, 'message': 'Ressource créée.'})

                

    return JsonResponse({'error': 'Méthode non autorisée'}, status=400)



@csrf_exempt

def admin_api_faqs_action(request):

    if request.method == 'POST':

        action = request.POST.get('action')

        faq_id = request.POST.get('id')

        

        if action == 'delete':

            FAQProfesseur.objects.filter(id=faq_id).delete()

            return JsonResponse({'success': True, 'message': 'FAQ supprimée.'})

            

        elif action == 'toggle_actif':

            faq = get_object_or_404(FAQProfesseur, id=faq_id)

            faq.actif = not faq.actif

            faq.save()

            return JsonResponse({'success': True, 'message': 'Statut modifié.'})

            

        elif action == 'save':

            question = request.POST.get('question', '')

            reponse = request.POST.get('reponse', '')

            ordre = request.POST.get('ordre_affichage', 0)

            

            if faq_id:

                faq = get_object_or_404(FAQProfesseur, id=faq_id)

                faq.question = question

                faq.reponse = reponse

                faq.ordre_affichage = ordre

                faq.save()

                return JsonResponse({'success': True, 'message': 'FAQ modifiée.'})

            else:

                FAQProfesseur.objects.create(

                    question=question,

                    reponse=reponse,

                    ordre_affichage=ordre

                )

                return JsonResponse({'success': True, 'message': 'FAQ créée.'})

                

    return JsonResponse({'error': 'Méthode non autorisée'}, status=400)





from django.http import Http404



def download_ressource_prof(request, res_id):

    """

    Vue publique pour télécharger dynamiquement un fichier de ressource.

    Redirige vers l'URL du fichier avec forçage du téléchargement (fl_attachment).

    """

    from .models import RessourceProfesseur

    from django.shortcuts import get_object_or_404, redirect

    

    res = get_object_or_404(RessourceProfesseur, id=res_id)

    if not res.fichier_pdf:

        raise Http404("Fichier non disponible.")

    

    url = res.fichier_pdf.url

    # Pour forcer le téléchargement (cross-origin) via Cloudinary, on injecte fl_attachment

    if 'cloudinary' in url and '/upload/' in url and 'fl_attachment' not in url:

        url = url.replace('/upload/', '/upload/fl_attachment/', 1)

        

    return redirect(url)





@csrf_exempt

@require_POST

def create_search_alert(request):

    """

    API endpoint pour recevoir l'alerte de recherche (Ajax).

    """

    from .models import SearchAlert

    from django.core.mail import send_mail

    from django.conf import settings

    import json

    

    try:

        data = json.loads(request.body)

        contact = data.get('contact', '').strip()

        matiere = data.get('matiere', '').strip()

        localisation = data.get('localisation', '').strip()

        

        if not contact:

            return JsonResponse({"success": False, "error": "Le contact est requis."})

            

        alert = SearchAlert.objects.create(

            contact_info=contact,

            matiere=matiere,

            localisation=localisation

        )

        

        # Envoi d'email directement à l'adresse spécifiée
        admin_from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'hello@profchezvous.com')
        destinataire_email = 'teddywillis222@gmail.com'
        sujet = f"[ProfChezVous] Nouvelle alerte de recherche - {matiere}"
        message = (
            f"Une nouvelle alerte de recherche a été créée (Aucun résultat trouvé).\n\n"
            f"Contact : {contact}\n"
            f"Matière recherchée : {matiere}\n"
            f"Localisation : {localisation}\n\n"
            f"Connectez-vous à l'administration pour suivre ce lead."
        )

        try:
            send_mail(
                sujet,
                message,
                admin_from_email,
                [destinataire_email],
                fail_silently=True,
            )
            logger.info(f"Email d'alerte de recherche envoyé avec succès à {destinataire_email} (contact: {contact}, matière: {matiere})")
        except Exception as e:
            logger.error(f"Erreur envoi email alerte de recherche à {destinataire_email}: {e}")
            pass

            

        return JsonResponse({"success": True, "message": "Alerte créée avec succès."})

        

    except Exception as e:

        return JsonResponse({"success": False, "error": str(e)})





@csrf_exempt

@require_http_methods(["POST"])

def toggle_reaction(request, prof_id):

    """Toggle a 👍 reaction on a teacher's presentation or methodology section.

    Works for both logged-in users and anonymous visitors (via session key)."""

    prof = get_object_or_404(TeacherProfile, id=prof_id)

    

    try:

        data = json.loads(request.body)

    except (json.JSONDecodeError, ValueError):

        return JsonResponse({"success": False, "error": "Données invalides."}, status=400)

    

    section = data.get("section")

    if section not in ("presentation", "methodologie"):

        return JsonResponse({"success": False, "error": "Section invalide."}, status=400)

    

    # Assurer qu'une session existe (même pour les anonymes)

    if not request.session.session_key:

        request.session.create()

    

    # Déterminer l'identifiant unique du visiteur

    if request.user.is_authenticated:

        lookup = {"professeur": prof, "section": section, "user": request.user}

    else:

        lookup = {"professeur": prof, "section": section, "session_key": request.session.session_key, "user": None}

    

    existing = ProfileReaction.objects.filter(**lookup).first()

    

    if existing:

        # Retirer le like

        existing.delete()

        if section == "presentation":

            prof.likes_presentation = max(0, (prof.likes_presentation or 0) - 1)

            prof.save(update_fields=["likes_presentation"])

        else:

            prof.likes_methodologie = max(0, (prof.likes_methodologie or 0) - 1)

            prof.save(update_fields=["likes_methodologie"])

        liked = False

    else:

        # Ajouter le like

        ProfileReaction.objects.create(**lookup)

        if section == "presentation":

            prof.likes_presentation = (prof.likes_presentation or 0) + 1

            prof.save(update_fields=["likes_presentation"])

        else:

            prof.likes_methodologie = (prof.likes_methodologie or 0) + 1

            prof.save(update_fields=["likes_methodologie"])

        liked = True

    

    count = (prof.likes_presentation or 0) if section == "presentation" else (prof.likes_methodologie or 0)

    return JsonResponse({"success": True, "liked": liked, "count": count})





@login_required

def prof_stats_view(request):

    """Page complète de statistiques pour le professeur connecté."""

    try:

        profile = request.user.profile

    except Profile.DoesNotExist:

        return redirect("finalisation_compte")



    if profile.role != Profile.ROLE_PROF:

        return redirect("home")



    try:

        teacher = request.user.teacher_profile

    except TeacherProfile.DoesNotExist:

        return redirect("prof_create_profile")



    # Statistiques des engagements

    engagements = teacher.engagements.all()

    nb_contrats_actifs = engagements.filter(

        statut_general=StatutGeneral.FINALISE

    ).exclude(type_engagement=EngagementType.ESSAI).count()

    nb_contrats_total = engagements.exclude(

        type_engagement=EngagementType.ESSAI

    ).exclude(

        statut_general__in=[StatutGeneral.REFUSE, StatutGeneral.ANNULE]

    ).count()



    context = {

        "teacher": teacher,

        "vues_mois": teacher.nombre_apparitions_mois,

        "visites_mois": teacher.nb_vues_mois,

        "contrats_actifs": nb_contrats_actifs,

        "contrats_total": nb_contrats_total,

        "total_favoris": teacher.total_favoris_historique,

        "likes_presentation": teacher.likes_presentation,

        "likes_methodologie": teacher.likes_methodologie,

    }



    return render(request, "core/prof_stats.html", context)







def test_ui_cards(request):

    "Vue de test pour comparer les designs de cartes professeur."

    teacher = TeacherProfile.objects.first()

    return render(request, "core/test_ui_cards.html", {"teacher": teacher})








# --- ADMIN API: AMBASSADEURS ---
from django.db.models import Sum

@login_required
def admin_api_ambassadeurs(request):
    """Retourne la liste des recommandations et des paiements en attente."""
    if not request.user.is_superuser:
        return JsonResponse({"error": "Non autorisé"}, status=403)
        
    try:
        from referrals.models import Referral, Reward, Ambassador
    except ImportError:
        return HttpResponse("<div>L'application referrals n'est pas installée.</div>")
        
    # Stats globales
    total_paid = Reward.objects.filter(status='PAID').aggregate(total=Sum('amount'))['total'] or 0
    total_pending = Reward.objects.filter(status='PENDING').aggregate(total=Sum('amount'))['total'] or 0
    
    # Recommandations nécessitant une action (Paiement)
    pending_rewards = Referral.objects.filter(status='REWARD_PENDING').order_by('-created_at')
    
    # Autres recommandations récentes
    recent_referrals = Referral.objects.exclude(status='REWARD_PENDING').order_by('-created_at')[:20]
    
    context = {
        'total_paid': total_paid,
        'total_pending': total_pending,
        'pending_rewards': pending_rewards,
        'recent_referrals': recent_referrals,
    }
    return render(request, "core/admin_dashboard/partials/ambassadeurs.html", context)

@login_required
def admin_api_ambassadeurs_action(request):
    """Action sur les ambassadeurs (payer une récompense, annuler, etc.)."""
    if not request.user.is_superuser or request.method != 'POST':
        return JsonResponse({"error": "Non autorisé"}, status=403)
        
    action = request.POST.get('action')
    referral_id = request.POST.get('referral_id')
    
    try:
        from referrals.models import Referral
        referral = Referral.objects.get(id=referral_id)
        
        if action == 'mark_paid':
            if referral.status == 'REWARD_PENDING' and hasattr(referral, 'reward'):
                referral.status = 'REWARD_PAID'
                referral.reward_paid_at = timezone.now()
                referral.save()
                
                reward = referral.reward
                reward.status = 'PAID'
                reward.payment_date = timezone.now()
                reward.admin = request.user
                reward.save()
                
                return JsonResponse({"success": True})
            else:
                return JsonResponse({"error": "État invalide pour paiement."}, status=400)
                
        elif action == 'cancel_referral':
            # Annuler ou refuser une recommandation
            referral.status = 'REJECTED'
            referral.save()
            if hasattr(referral, 'reward') and referral.reward.status == 'PENDING':
                referral.reward.status = 'CANCELLED'
                referral.reward.save()
            return JsonResponse({"success": True})
            
    except Exception as e:
        return JsonResponse({"error": str(e)}, status=500)
        
    return JsonResponse({"error": "Action inconnue."}, status=400)

from django.contrib.admin.views.decorators import staff_member_required
from django.http import HttpResponse

@staff_member_required
def reset_stats_mensuelles(request):
    """
    Reinitialise les statistiques mensuelles des professeurs.
    A executer (en visitant l'URL) le 1er de chaque mois.
    """
    from .models import TeacherProfile
    
    # 1. On compte les profs avant
    count = TeacherProfile.objects.count()
    
    # 2. On met tout a zero en une seule requete optimisee
    TeacherProfile.objects.all().update(
        nb_vues_mois=0,
        nombre_apparitions_mois=0
    )
    
    # 3. Message de confirmation
    html = f"""
    <html>
        <body style="font-family: sans-serif; text-align: center; margin-top: 100px;">
            <h1 style="color: #2e7d32;">&#9989; Statistiques reinitialisees avec succes</h1>
            <p>Les compteurs mensuels (Vues et Apparitions) de <strong>{count} professeurs</strong> ont ete remis a 0.</p>
            <a href="/admin/" style="display: inline-block; margin-top: 20px; padding: 10px 20px; background: #007bff; color: white; text-decoration: none; border-radius: 5px;">Retour a l'administration</a>
        </body>
    </html>
    """
    return HttpResponse(html)

def selection_personnalisee(request, uuid):
    from .models import ParentSelection
    from django.shortcuts import get_object_or_404, render

    selection = get_object_or_404(ParentSelection, id=uuid)

    # Récupérer tous les profs liés (sans filtrer par statut, car l'admin les a choisis manuellement)
    professeurs = selection.professeurs.all()

    from django.db.models import Case, When, IntegerField

    # Appliquer les mêmes annotations que la page de recherche (moyenne_avis, nombre_avis, etc.)
    professeurs = annotate_teachers_with_ratings(professeurs)

    # Si un ordre personnalisé a été défini, respecter cet ordre exact (du haut vers le bas)
    if selection.ordre_professeurs:
        order_cases = [When(id=pk, then=pos) for pos, pk in enumerate(selection.ordre_professeurs)]
        professeurs = professeurs.annotate(
            _ordre_selection=Case(*order_cases, default=9999, output_field=IntegerField())
        ).order_by('_ordre_selection')

    context = {
        "selection": selection,
        "professeurs": professeurs,
        "is_selection_page": True,
    }
    return render(request, 'core/selection_page.html', context)



def api_cron_check_essais(request):
    """
    Point d'entrée pour le service de Cron externe (ex: cron-job.org).
    Sécurisé par un token statique.
    """
    from django.conf import settings
    from django.http import JsonResponse, HttpResponse
    from django.core.management import call_command
    
    # Jeton de sécurité basique (peut être mis dans les variables d'environnement .env)
    EXPECTED_TOKEN = getattr(settings, 'CRON_SECRET_TOKEN', 'eCxnh2J54foTuWMoeQtRU7BURLa8B7vs4u1q_OkO5uw')
    
    token = request.GET.get('token')
    if token != EXPECTED_TOKEN:
        return JsonResponse({'error': 'Unauthorized'}, status=403)
        
    try:
        # Exécute la commande que nous avons créée précédemment
        call_command('check_essais')
        return JsonResponse({'success': True, 'message': 'Cron check_essais exécuté avec succès.'})
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


def api_cron_verifier_regularite(request):
    """
    Point d'entrée pour le service de Cron externe (cron-job.org).
    Exécute la vérification hebdomadaire de régularité des bilans.
    """
    from io import StringIO
    from django.conf import settings
    from django.core.management import call_command

    EXPECTED_TOKEN = getattr(settings, 'CRON_SECRET_TOKEN', 'eCxnh2J54foTuWMoeQtRU7BURLa8B7vs4u1q_OkO5uw')
    token = request.GET.get('token')
    if token != EXPECTED_TOKEN:
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    try:
        out = StringIO()
        call_command('verifier_regularite_bilans', stdout=out)
        return JsonResponse({
            'success': True,
            'message': out.getvalue().strip() or 'Contrôle de régularité exécuté avec succès.'
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)


def api_cron_rappel_profils_incomplets(request):
    """
    Point d'entrée pour le service de Cron externe (cron-job.org).
    Envoie le rappel mensuel aux parents/apprenants au profil incomplet.
    """
    from io import StringIO
    from django.conf import settings
    from django.core.management import call_command

    EXPECTED_TOKEN = getattr(settings, 'CRON_SECRET_TOKEN', 'eCxnh2J54foTuWMoeQtRU7BURLa8B7vs4u1q_OkO5uw')
    token = request.GET.get('token')
    if token != EXPECTED_TOKEN:
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    try:
        out = StringIO()
        call_command('rappel_profils_incomplets', stdout=out)
        return JsonResponse({
            'success': True,
            'message': out.getvalue().strip() or 'Rappel profils incomplets exécuté avec succès.'
        })
    except Exception as e:
        return JsonResponse({'success': False, 'error': str(e)}, status=500)

from django.http import JsonResponse, HttpResponse
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required

@login_required
@require_POST
def api_mark_visite_guidee_vue(request):
    try:
        if hasattr(request.user, 'teacher_profile'):
            teacher = request.user.teacher_profile
            teacher.a_vu_visite_guidee = True
            teacher.save(update_fields=['a_vu_visite_guidee'])
        if hasattr(request.user, 'profile'):
            user_profile = request.user.profile
            user_profile.a_vu_visite_guidee = True
            user_profile.save(update_fields=['a_vu_visite_guidee'])
        return JsonResponse({"status": "success"})
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=400)


@login_required
def prof_formation_suivi(request):
    """
    Mini-formation d'onboarding au suivi pédagogique pour les professeurs :
    4 vidéos YouTube courtes + atelier pratique interactif avec feedback instantané.
    """
    try:
        profile = request.user.profile
    except Exception:
        return redirect("home")

    if profile.role != Profile.ROLE_PROF:
        return redirect("home")

    try:
        teacher = request.user.teacher_profile
    except Exception:
        return redirect("prof_create_profile")

    return render(request, "core/prof_formation_suivi.html", {
        "teacher": teacher,
        "prof_nom": f"{teacher.prenom} {teacher.nom}".strip(),
        "etape_actuelle": teacher.formation_suivi_etape or 1,
        "terminee": teacher.formation_suivi_terminee,
    })


def _is_gibberish_text(text, min_words=4, min_chars=18):
    """
    Détecteur anti-charabia simple pour rejeter les saisies aléatoires au clavier.
    """
    import re
    if not text or not isinstance(text, str):
        return True
    cleaned = text.strip()
    if len(cleaned) < min_chars:
        return True

    words = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]{2,}", cleaned)
    if len(words) < min_words:
        return True

    if min_words >= 4 and len({w.lower() for w in words}) < 3:
        return True

    # Caractères identiques répétés 4 fois ou plus (ex: "aaaa")
    if re.search(r"(.)\1{3,}", cleaned.lower()):
        return True

    # Suites de 5 consonnes ou plus consécutives (rare en français, typique du charabia)
    if re.search(r"[bcdfghjklmnpqrstvwxzç]{5,}", cleaned.lower()):
        return True

    # Ratio de voyelles parmi les lettres
    letters = re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ]", cleaned.lower())
    if not letters:
        return True
    vowels = re.findall(r"[aeiouyàâäéèêëîïôöùûüÿ]", cleaned.lower())
    ratio = len(vowels) / len(letters)
    if ratio < 0.20 or ratio > 0.80:
        return True

    # Longueur moyenne ou maximale aberrante des mots
    if any(len(w) > 22 for w in words):
        return True

    return False


def _validate_aicha_simulation(sim_data):
    """
    Valide côté serveur la grille de réussite stricte et l'anti-charabia pour le cas d'Aïcha.
    """
    errors = []
    if not isinstance(sim_data, dict):
        return ["Données de simulation manquantes ou invalides."]

    objectifs = (sim_data.get("objectifs") or "").strip()
    if _is_gibberish_text(objectifs, min_words=4, min_chars=18):
        errors.append("Le champ « Objectifs de la séance » ne contient pas de formulation pédagogique valide.")

    notions = sim_data.get("notions") or []
    if not isinstance(notions, list) or len(notions) < 2:
        errors.append("Vous devez saisir au moins 2 notions distinctes (les types de phrases et les groupes verbaux).")
    else:
        phrase_notion = None
        verbe_notion = None
        for n in notions:
            name = (n.get("name") or "").strip()
            if _is_gibberish_text(name, min_words=2, min_chars=6):
                errors.append(f"L'intitulé de notion « {name or 'vide'} » n'est pas valide.")
                continue
            low = name.lower()
            if any(k in low for k in ("phrase", "type", "classement")):
                phrase_notion = n
            if any(k in low for k in ("verbe", "verbal", "verbaux", "groupe")):
                verbe_notion = n

        if not phrase_notion or not verbe_notion:
            errors.append("Précisez clairement dans vos intitulés les deux notions du scénario : les types de phrases et les groupes verbaux.")
        else:
            try:
                p_score = int(phrase_notion.get("score"))
            except (TypeError, ValueError):
                p_score = -1
            if p_score not in (1, 2):
                errors.append("Le score sur les types de phrases doit être 1/3 (ou 2/3 maximum toléré) : Aïcha commet encore 2 erreurs seule.")

            try:
                v_score = int(verbe_notion.get("score"))
            except (TypeError, ValueError):
                v_score = -1
            if v_score != 3:
                errors.append("Le score sur les groupes verbaux doit être strictement 3/3 (maîtrisé sans difficulté).")

    has_diff = bool(sim_data.get("hasDiff"))
    difficultes = (sim_data.get("difficultes") or "").strip()
    if not has_diff:
        errors.append("Vous devez cocher « Oui » aux difficultés rencontrées (Aïcha se précipite et échoue en autonomie).")
    elif _is_gibberish_text(difficultes, min_words=4, min_chars=18):
        errors.append("Le champ « Difficultés rencontrées » ne contient pas de description pédagogique valide.")

    taches = (sim_data.get("taches") or "").strip()
    if _is_gibberish_text(taches, min_words=4, min_chars=18):
        errors.append("Le champ « Tâches à domicile » est requis et doit contenir une véritable consigne d'exercice.")

    return errors


@login_required
@require_POST
def api_prof_formation_suivi_progress(request):
    """
    Enregistre la progression de la mini-formation (étape 1 à 5, ou complétion finale).
    """
    try:
        if not hasattr(request.user, 'teacher_profile'):
            return JsonResponse({"status": "error", "message": "Profil professeur introuvable."}, status=403)

        import json
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
        step = int(data.get('step', 1))
        completed = bool(data.get('completed', False))

        teacher = request.user.teacher_profile
        current_step = teacher.formation_suivi_etape or 1
        update_fields = []

        # Empêcher de sauter plusieurs étapes d'un coup si la formation n'est pas encore terminée
        if not teacher.formation_suivi_terminee and step > current_step + 1:
            return JsonResponse({
                "status": "error",
                "message": "Veuillez valider les étapes précédentes avant d'accéder à celle-ci."
            }, status=400)

        if step > current_step:
            teacher.formation_suivi_etape = min(step, 5)
            update_fields.append('formation_suivi_etape')

        if completed and not teacher.formation_suivi_terminee:
            sim_data = data.get('simulation_data')
            errors = _validate_aicha_simulation(sim_data)
            if errors:
                return JsonResponse({
                    "status": "error",
                    "message": errors[0],
                    "errors": errors
                }, status=400)

            teacher.formation_suivi_terminee = True
            update_fields.append('formation_suivi_terminee')
            if 'formation_suivi_etape' not in update_fields:
                teacher.formation_suivi_etape = 5
                update_fields.append('formation_suivi_etape')

        if update_fields:
            teacher.save(update_fields=update_fields)

        return JsonResponse({
            "status": "success",
            "etape": teacher.formation_suivi_etape,
            "terminee": teacher.formation_suivi_terminee
        })
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=400)


def pwa_manifest(request):
    """Manifeste PWA ciblant l'ouverture directe sur la messagerie."""
    from django.templatetags.static import static

    icon_192 = static("core/images/favicon-192x192.png")
    manifest = {
        "name": "Prof Chez Vous — Discussions",
        "short_name": "Discussions PCV",
        "description": "Accédez rapidement à vos discussions Prof Chez Vous.",
        "start_url": "/messagerie/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#16a34a",
        "icons": [
            {
                "src": icon_192,
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            }
        ],
    }
    return JsonResponse(manifest, content_type="application/manifest+json")


def pwa_service_worker(request):
    """Service Worker minimal (cache statique léger, données HTML/API toujours temps réel)."""
    from django.http import HttpResponse

    sw_js = """const CACHE_NAME = 'pcv-static-v1';

self.addEventListener('install', (event) => {
    self.skipWaiting();
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys().then((keys) =>
            Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
        ).then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const req = event.request;
    if (req.method !== 'GET') return;
    const url = new URL(req.url);
    if (url.origin !== self.location.origin) return;

    // Ne mettre en cache que les ressources statiques ; laisser HTML/API 100% live
    if (!url.pathname.startsWith('/static/')) return;

    event.respondWith(
        caches.open(CACHE_NAME).then((cache) =>
            cache.match(req).then((cached) => {
                const fetched = fetch(req).then((resp) => {
                    if (resp && resp.status === 200) {
                        cache.put(req, resp.clone());
                    }
                    return resp;
                }).catch(() => cached);
                return cached || fetched;
            })
        )
    );
});
"""
    response = HttpResponse(sw_js, content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response

