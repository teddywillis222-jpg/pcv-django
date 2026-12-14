import logging
from django.core.mail import send_mail
from django.conf import settings
from django.contrib.sites.models import Site
from django.urls import reverse
from .models import Profile

logger = logging.getLogger(__name__)

JOURS_FR = ['Lundi', 'Mardi', 'Mercredi', 'Jeudi', 'Vendredi', 'Samedi', 'Dimanche']
MOIS_FR = ['', 'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août', 'Septembre', 'Octobre', 'Novembre', 'Décembre']

def format_date_fr(dt):
    """Formatte une datetime en français de manière déterministe."""
    jour = JOURS_FR[dt.weekday()]
    mois = MOIS_FR[dt.month].lower()
    return f"{jour} {dt.day} {mois} {dt.year} à {dt.strftime('%Hh%M')}"

def send_welcome_email(user, profile):
    """
    Envoie un email de bienvenue synchrone et protégé.
    Si l'envoi échoue, l'erreur est loguée proprement sans bloquer l'inscription.
    """
    # Garde : pas d'email = pas d'envoi
    if not user.email:
        logger.warning("Aucun email pour l'utilisateur %s (id=%s), email de bienvenue ignoré.", user.username, user.pk)
        return False

    name = user.first_name or user.username

    # Détermination du template en fonction du rôle
    if profile.role == Profile.ROLE_PARENT:
        sujet_parent = "Bienvenue chez Prof Chez Vous – L'excellence académique commence ici"
        message_parent = f"""Bonjour {name},

Nous sommes ravis de vous compter parmi les familles qui choisissent l’exigence pour la réussite de leurs enfants.

En rejoignant Prof Chez Vous, vous n’avez pas simplement accès à un catalogue de professeurs : vous accédez à un écosystème sécurisé conçu pour transformer le potentiel de votre enfant en résultats concrets.

Ce qui vous attend désormais :

La Certification : Tous les professeurs présents sur la plateforme passent par un processus de vérification rigoureux (diplômes et identité).
Espaces de Suivi Dédiés : Pour chaque matière (engagement) souscrite, vous disposez d'un espace de suivi exclusif.
Maîtrise du Niveau : Pilotez en temps réel la progression et le niveau de votre enfant dans chaque discipline spécifique grâce à votre tableau de bord.
Confidentialité Totale : Vos échanges et vos données sont protégés par notre infrastructure sur-mesure.

Votre première étape ? Complétez le profil de votre premier enfant pour nous aider à lui proposer les profils les plus adaptés à ses besoins.

Bienvenue dans l'élite,

L'équipe Prof Chez Vous."""
        sujet = sujet_parent
        message = message_parent

    elif profile.role == Profile.ROLE_PROF:
        sujet_prof = "Bienvenue chez Prof Chez Vous – Activez votre profil d'élite"
        message_prof = f"""Cher(e) {name},

Nous sommes honorés de votre inscription sur Prof Chez Vous. Vous rejoignez aujourd'hui une communauté qui place la pédagogie, l'expertise et la rigueur au sommet des priorités.

Comme vous l'avez constaté, vous avez été redirigé vers la création de votre profil professionnel. C’est l’étape la plus cruciale de votre parcours chez nous.

Pourquoi soigner votre profil dès maintenant ?

La Certification : Un profil complet est le préalable à l'obtention du badge "Certifié". Préparez vos justificatifs (CNI et Diplômes) pour notre équipe de modération.

La Visibilité : Plus votre profil est précis, plus vous inspirez confiance aux parents exigeants qui recherchent le meilleur pour leurs enfants.

L'Outil de Travail : Une fois votre profil validé, vous accéderez à votre espace pour gérer vos engagements et utiliser nos outils de suivi digitalisés.

Prenez le temps de bien remplir chaque section. Votre expertise mérite d'être mise en valeur avec précision.

Votre mission commence ici : Enseigner, Inspirer, Réussir.

Professionnellement,

La Direction, Prof Chez Vous."""
        sujet = sujet_prof
        message = message_prof

    elif profile.role == Profile.ROLE_APPRENANT:
        sujet_apprenant = "Prêt(e) pour le sommet ? Bienvenue sur Prof Chez Vous !"
        message_apprenant = f"""Salut {name},

Bienvenue sur la plateforme qui va changer ta manière d'apprendre. Ici, on ne fait pas que du "soutien scolaire", on te donne les clés pour maîtriser tes matières et viser l'excellence.

Avec ton compte Prof Chez Vous :

Trouve ton mentor : Accède à une sélection de professeurs passionnés et certifiés pour t'accompagner dans tes objectifs.

Suis ta progression : Pour chaque matière, visualise tes avancées et tes points d'amélioration grâce aux bilans de tes enseignants.

Le coaching PCV : Reste attentif à tes e-mails ! Chaque semaine, nous t'enverrons des conseils exclusifs et des méthodes éprouvées pour booster ta productivité et ton mental.

Le chemin vers tes résultats commence ici. Connecte-toi, choisis ton expert et prépare-toi à briller.

À très vite,

L'équipe Prof Chez Vous."""
        sujet = sujet_apprenant
        message = message_apprenant

    else:
        logger.info("Rôle inconnu '%s' pour %s, email de bienvenue ignoré.", profile.role, user.username)
        return False

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )

        logger.info("Email de bienvenue envoyé avec succès à %s (%s).", user.email, profile.role)
        return True

    except Exception as e:
        logger.error(
            "Échec d'envoi de l'email de bienvenue à %s (user_id=%s, role=%s) : %s",
            user.email, user.pk, profile.role, e,
            exc_info=True,
        )
        return False

def get_full_url(path):
    try:
        domain = Site.objects.get_current().domain
    except Exception:
        domain = "profchezvousapp.com"
    domain = domain.strip().replace("http://", "").replace("https://", "").rstrip("/")
    if "localhost" in domain or "127.0.0.1" in domain:
        protocol = "http"
    else:
        protocol = "https"
    if not path.startswith("/"):
        path = "/" + path
    return f"{protocol}://{domain}{path}"

def send_teacher_approved_email(user, teacher_profile):
    if not user.email:
        return False

    name = f"{teacher_profile.prenom} {teacher_profile.nom}".strip() or user.first_name or user.username
    formation_url = get_full_url(reverse("prof_formation_suivi"))
    dashboard_url = get_full_url(reverse("prof_dashboard"))
    cgu_url = get_full_url(reverse("cgu"))
    privacy_url = get_full_url(reverse("politique_confidentialite"))

    sujet = "Dossier approuvé ! Une dernière étape avant la publication de votre profil"
    message = f"""Bonjour {name},

Après étude de votre dossier, notre équipe a le plaisir de vous annoncer que celui-ci a été approuvé !

Cette validation confirme que votre profil satisfait aux exigences administratives et documentaires de Prof Chez Vous.

UNE DERNIÈRE ÉTAPE AVANT LA PUBLICATION DE VOTRE PROFIL : OBTENEZ LE BADGE « FORMÉ AU SUIVI PÉDAGOGIQUE »

Prof Chez Vous accorde une place centrale au suivi pédagogique afin de garantir aux familles un accompagnement structuré et une visibilité régulière sur le niveau de maîtrise de leur enfant.

Pour maintenir ce niveau d'exigence, chaque enseignant présenté aux familles doit maîtriser notre espace de suivi pédagogique. L'obtention du badge « Formé au suivi pédagogique » est donc désormais une condition obligatoire pour la publication et la visibilité de votre profil sur la plateforme.

Comment obtenir votre badge ? (~5 minutes)

Nous avons conçu un parcours court et pratique pour vous familiariser avec cet outil :

- 2 courts guides illustrés : pour découvrir l'espace de suivi, comprendre son fonctionnement et apprendre à renseigner correctement vos bilans de séance.
- 1 simulation pratique : pour mettre vos acquis en application à partir d'une situation pédagogique concrète.
- Votre badge officiel : dès la réussite de la simulation, vous obtenez le badge « Formé au suivi pédagogique ».

Ce que cela débloque pour vous

Une fois le badge obtenu, votre profil devient immédiatement publiable et visible auprès des familles (sous réserve du respect des autres conditions applicables), avec la distinction officielle attestant de votre maîtrise du suivi pédagogique.

Franchissez cette dernière étape dès maintenant pour finaliser votre intégration :

👉 Démarrer ma formation et obtenir mon badge :
{formation_url}

Vous pouvez également accéder à tout moment à votre espace personnel :
{dashboard_url}

Nos Conditions Générales d'Utilisation ({cgu_url}) et notre Politique de Confidentialité ({privacy_url}) sont consultables à tout moment.

Toute l'équipe vous souhaite une excellente intégration au sein de Prof Chez Vous et compte sur votre engagement pour offrir aux familles un suivi pédagogique de qualité.

Cordialement,

L'équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
        logger.info("Email de validation envoyé avec succès à %s.", user.email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email de validation à %s : %s", user.email, e, exc_info=True)
        return False

def send_teacher_incomplete_email(user, teacher_profile, reason):
    if not user.email:
        return False
    
    name = teacher_profile.nom or user.first_name or user.username
    edit_url = get_full_url(reverse("prof_create_profile"))

    sujet = "Action requise : Optimisation de votre dossier Prof Chez Vous"
    message = f"""Cher(e) {name},

Nous avons bien reçu vos documents. Pour garantir le standard d'excellence de la plateforme, une mise à jour de votre profil est nécessaire avant sa publication.

Motif(s) de la mise en attente :

{reason}

Ce que vous devez faire :
1. Connectez-vous à votre espace.
2. Rectifiez les éléments mentionnés ci-dessus.
3. Soumettez à nouveau votre profil.

Vous pouvez mettre à jour votre profil via ce lien :
{edit_url}

Nous vous rappelons que vous pouvez resoumettre votre dossier à tout moment pour étude.

L'équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
        logger.info("Email de dossier incomplet envoyé avec succès à %s.", user.email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email de dossier incomplet à %s : %s", user.email, e, exc_info=True)
        return False


def send_essai_scheduled_email(professor_user, engagement):
    """
    Email envoyé au professeur lorsqu'un parent ou apprenant programme un cours d'essai.
    """
    if not professor_user.email:
        logger.warning("Aucun email pour le professeur %s (id=%s), notification d'essai programmé ignorée.", professor_user.username, professor_user.pk)
        return False

    prof_email = professor_user.email
    prof_name = engagement.professeur.prenom or professor_user.first_name or "Professeur"
    parent_name = engagement.parent_apprenant.first_name or "Un parent"
    matiere = engagement.matiere or "Non précisée"
    classe = engagement.classe or "Non précisée"
    mode = engagement.get_mode_de_cours_display() if hasattr(engagement, 'get_mode_de_cours_display') else (engagement.mode_de_cours or "Non précisé")

    # Date et heure de l'essai
    date_str = ""
    if engagement.date_heure_essai:
        from django.utils import timezone as tz
        dt_local = tz.localtime(engagement.date_heure_essai)
        date_str = format_date_fr(dt_local)

    dashboard_url = get_full_url(reverse("prof_dashboard"))

    sujet = "Nouvelle demande de cours d'essai – Prof Chez Vous"
    message = f"""Bonjour Professeur {prof_name},

Excellente nouvelle ! {parent_name} vient de programmer un cours d'essai avec vous sur Prof Chez Vous.

Voici les détails de la demande :

    Matière : {matiere}
    Classe : {classe}
    Mode de cours : {mode}"""

    if date_str:
        message += f"""
    Date proposée : {date_str}"""

    if engagement.lien_cours_essai:
        message += f"""
    Plateforme : {engagement.plateforme_visio_preferee or 'En ligne'}
    Lien de la salle : {engagement.lien_cours_essai}"""

    message += f"""

L'étape suivante est entre vos mains : connectez-vous à votre espace professeur pour consulter la demande complète et confirmer (ou proposer un autre créneau).

Accéder à mon tableau de bord :
{dashboard_url}

Conseil : Les professeurs qui répondent rapidement obtiennent un meilleur score de réactivité et sont davantage mis en avant auprès des familles.

Professionnellement,

L'équipe Prof Chez Vous."""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[prof_email],
            fail_silently=False,
        )
        logger.info("Email de notification d'essai programmé envoyé avec succès à %s.", prof_email)
    except Exception as e:
        logger.error("Échec d'envoi de l'email d'essai programmé à %s : %s", prof_email, e, exc_info=True)
            
    return True


def send_essai_confirmed_email(parent_user, engagement):
    """
    Email envoyé au parent ou apprenant lorsque le professeur confirme le cours d'essai.
    """
    if not parent_user.email:
        logger.warning("Aucun email pour %s (id=%s), notification de confirmation d'essai ignorée.", parent_user.username, parent_user.pk)
        return False

    parent_email = parent_user.email
    parent_name = parent_user.first_name or parent_user.username or "Cher utilisateur"
    prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip() or "Votre professeur"
    matiere = engagement.matiere or "Non précisée"

    # Date et heure de l'essai
    if engagement.date_heure_essai:
        from django.utils import timezone as tz
        dt_local = tz.localtime(engagement.date_heure_essai)
        try:
            date_str = format_date_fr(dt_local)
        except Exception:
            date_str = dt_local.strftime('%d/%m/%Y à %H:%M')
    else:
        date_str = "Date non précisée"

    from django.urls import reverse
    from .models import Conversation
    from .choices import ConversationStatus

    # Récupération ou création garantie de la conversation privée pour cet essai
    conversation = getattr(engagement, 'conversation', None)
    if not conversation and engagement.professeur and engagement.parent_apprenant:
        conversation = Conversation.objects.filter(
            professeur=engagement.professeur,
            parent=engagement.parent_apprenant
        ).first()

    if not conversation and engagement.professeur and engagement.parent_apprenant:
        conversation = Conversation.objects.create(
            professeur=engagement.professeur,
            parent=engagement.parent_apprenant,
            statut_conversation=ConversationStatus.ENGAGEMENT_EN_COURS,
            engagement_actif=engagement
        )

    if conversation:
        # S'assurer que les deux participants font bien partie du ManyToMany
        if engagement.professeur and engagement.professeur.user:
            conversation.participants.add(engagement.professeur.user)
        if engagement.parent_apprenant:
            conversation.participants.add(engagement.parent_apprenant)

        if not conversation.engagement_actif:
            conversation.engagement_actif = engagement
            conversation.save(update_fields=['engagement_actif'])

        if engagement.conversation_id != conversation.id:
            engagement.conversation = conversation
            engagement.save(update_fields=['conversation'])

        conversation_url = get_full_url(reverse("conversation_detail", kwargs={"conversation_id": conversation.id}))
    else:
        conversation_url = get_full_url(reverse("messagerie"))

    sujet = f"Votre essai avec {prof_name} est confirmé"
    is_parent = hasattr(parent_user, 'parent')

    visio_info_txt = ""
    visio_info_html = ""
    if engagement.lien_cours_essai:
        plat = engagement.plateforme_visio_preferee or "En ligne"
        visio_info_txt = f"\nPlateforme : {plat}\nLien d'accès : {engagement.lien_cours_essai}"
        visio_info_html = f'<p style="margin: 4px 0; font-size: 14px;"><strong>Plateforme :</strong> {plat}</p><p style="margin: 4px 0; font-size: 14px;"><strong>Lien d\'accès :</strong> <a href="{engagement.lien_cours_essai}" target="_blank" style="color: #2563eb; font-weight: bold;">Accéder à la salle de cours ↗</a></p>'

    if is_parent:
        suivi_text = (
            "Avec Access+, vous pourrez suivre les séances de votre enfant grâce à un espace dédié : notions travaillées, acquis observés, difficultés rencontrées et points à renforcer.\n"
            "Vous gardez ainsi une visibilité sur l'accompagnement de votre enfant, séance après séance."
        )
        suivi_text_html = (
            "Avec Access+, vous pourrez suivre les séances de votre enfant grâce à un espace dédié : notions travaillées, acquis observés, difficultés rencontrées et points à renforcer.<br>"
            "Vous gardez ainsi une visibilité sur l'accompagnement de votre enfant, séance après séance."
        )
    else:
        suivi_text = (
            "Avec Access+, vous pourrez suivre vos séances grâce à un espace dédié : notions travaillées, acquis observés, difficultés rencontrées et points à renforcer.\n"
            "Vous gardez ainsi une visibilité sur votre accompagnement, séance après séance."
        )
        suivi_text_html = (
            "Avec Access+, vous pourrez suivre vos séances grâce à un espace dédié : notions travaillées, acquis observés, difficultés rencontrées et points à renforcer.<br>"
            "Vous gardez ainsi une visibilité sur votre accompagnement, séance après séance."
        )

    message = f"""Bonjour {parent_name},

Bonne nouvelle !
Le professeur {prof_name} vient de confirmer votre cours d'essai.

Votre rendez-vous
Professeur : {prof_name}
Matière : {matiere}
Date et heure : {date_str}{visio_info_txt}

Votre prochaine étape
Échangez dès maintenant avec le professeur pour confirmer le lieu exact de l'essai et préparer votre rendez-vous.

[ 💬 Échanger avec le professeur ]
{conversation_url}

Et si vous décidez de poursuivre après l'essai ?
Votre accompagnement peut aller plus loin.
{suivi_text}
Access+ — 2 000 FCFA/mois
Vous pourrez découvrir et activer cette formule lorsque vous déciderez de poursuivre l'accompagnement.
Nous vous souhaitons une excellente première séance.

L'équipe Prof Chez Vous"""

    html_message = f"""<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
</head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif; color: #1e293b; line-height: 1.6; margin: 0; padding: 20px; background-color: #f8fafc;">
    <div style="max-width: 600px; margin: 0 auto; background: #ffffff; border-radius: 12px; border: 1px solid #e2e8f0; padding: 30px; box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.05);">
        <p style="font-size: 16px; margin-top: 0;">Bonjour {parent_name},</p>
        
        <p style="font-size: 16px; font-weight: bold; color: #16a34a; margin-bottom: 5px;">Bonne nouvelle !</p>
        <p style="font-size: 15px; margin-top: 0;">Le professeur <strong>{prof_name}</strong> vient de confirmer votre cours d'essai.</p>
        
        <div style="background-color: #f8fafc; border: 1px solid #e2e8f0; border-radius: 8px; padding: 16px 20px; margin: 20px 0;">
            <p style="font-weight: bold; margin-top: 0; margin-bottom: 10px; color: #0f172a;">Votre rendez-vous</p>
            <p style="margin: 4px 0; font-size: 14px;"><strong>Professeur :</strong> {prof_name}</p>
            <p style="margin: 4px 0; font-size: 14px;"><strong>Matière :</strong> {matiere}</p>
            <p style="margin: 4px 0; font-size: 14px;"><strong>Date et heure :</strong> {date_str}</p>
            {visio_info_html}
        </div>
        
        <p style="font-weight: bold; margin-bottom: 5px; color: #0f172a;">Votre prochaine étape</p>
        <p style="font-size: 15px; margin-top: 0;">Échangez dès maintenant avec le professeur pour confirmer le lieu exact de l'essai et préparer votre rendez-vous.</p>
        
        <div style="margin: 25px 0;">
            <a href="{conversation_url}" target="_blank" rel="noopener noreferrer" style="background-color: #16a34a; color: #ffffff; padding: 12px 24px; text-decoration: none; border-radius: 8px; font-weight: bold; font-size: 15px; display: inline-block;">
                💬 Échanger avec le professeur
            </a>
        </div>
        
        <hr style="border: none; border-top: 1px solid #e2e8f0; margin: 25px 0;">
        
        <p style="font-weight: bold; margin-bottom: 5px; color: #0f172a;">Et si vous décidez de poursuivre après l'essai ?</p>
        <p style="font-size: 14px; margin-top: 0; color: #334155;">Votre accompagnement peut aller plus loin.<br>
        {suivi_text_html}</p>
        
        <p style="font-size: 15px; font-weight: bold; color: #b45309; margin: 15px 0 5px 0;">Access+ — 2 000 FCFA/mois</p>
        <p style="font-size: 14px; color: #64748b; margin-top: 0;">Vous pourrez découvrir et activer cette formule lorsque vous déciderez de poursuivre l'accompagnement.</p>
        
        <p style="font-size: 15px; margin-top: 25px;">Nous vous souhaitons une excellente première séance.</p>
        
        <p style="font-size: 15px; font-weight: bold; color: #0f172a; margin-bottom: 0;">L'équipe Prof Chez Vous</p>
    </div>
</body>
</html>"""

    try:
        from django.core.mail import send_mail
        from django.conf import settings
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[parent_email],
            fail_silently=False,
            html_message=html_message,
        )
        logger.info("Email de confirmation d'essai envoyé avec succès à %s.", parent_email)
    except Exception as e:
        logger.error("Échec d'envoi de l'email de confirmation d'essai à %s : %s", parent_email, e, exc_info=True)
    return True


def send_video_approved_email(video):
    """
    Notifie le professeur par email que sa vidéo a été validée et est désormais visible.
    """
    user = video.teacher.user
    if not user.email:
        logger.warning("Aucun email pour le professeur %s (vidéo id=%s), email ignoré.", user.username, video.id)
        return False

    prof_name = f"{video.teacher.prenom} {video.teacher.nom}".strip() or user.username
    titre_video = video.titre or "Vidéo de présentation"
    profile_url = get_full_url(reverse("professeur_detail", kwargs={"teacher_slug": video.teacher.slug}))

    sujet = "Félicitations ! Votre vidéo de présentation est validée – Prof Chez Vous"
    message = f"""Bonjour {prof_name},

Excellente nouvelle ! L'équipe pédagogique de Prof Chez Vous vient de valider votre vidéo "{titre_video}".

Elle est dès à présent visible en tête de votre profil public par tous les parents et apprenants consultant votre fiche.

Cette vidéo renforce considérablement l'attractivité de votre profil et permet aux familles de découvrir votre approche et votre personnalité avant de réserver leur premier cours d'essai.

Consulter votre profil public :
{profile_url}

Merci pour votre engagement et votre rigueur,

Cordialement,
L'équipe Prof Chez Vous."""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
        logger.info("Email de validation vidéo envoyé avec succès à %s (vidéo %s).", user.email, video.id)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email de validation vidéo à %s : %s", user.email, e, exc_info=True)
        return False


def send_video_rejected_email(video, suggestions):
    """
    Notifie le professeur par email que sa vidéo nécessite des améliorations, avec les conseils de l'admin.
    """
    user = video.teacher.user
    if not user.email:
        logger.warning("Aucun email pour le professeur %s (vidéo id=%s), email ignoré.", user.username, video.id)
        return False

    prof_name = f"{video.teacher.prenom} {video.teacher.nom}".strip() or user.username
    titre_video = video.titre or "Vidéo de présentation"
    upload_url = get_full_url(reverse("prof_video_presentation"))

    sujet = "Votre vidéo de présentation nécessite quelques ajustements – Prof Chez Vous"
    message = f"""Bonjour {prof_name},

Nous vous remercions pour la soumission de votre vidéo "{titre_video}".

Afin de garantir le plus haut niveau d'excellence et de maximiser vos chances de convaincre les parents, notre équipe a visionné attentivement votre vidéo. 

Celle-ci n'a pas pu être validée en l'état, mais voici nos retours et suggestions pour vous aider à la perfectionner :

--------------------------------------------------
CONSEILS & SUGGESTIONS DE L'ÉQUIPE :
{suggestions}
--------------------------------------------------

Comment faire pour soumettre votre vidéo corrigée ?
1. Rendez-vous dans votre espace de gestion vidéo :
{upload_url}
2. Soumettez votre nouveau lien YouTube une fois les ajustements réalisés.

Notre équipe se fera un plaisir de l'examiner à nouveau avec la plus grande bienveillance.

À très vite,
L'équipe Prof Chez Vous."""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[user.email],
            fail_silently=False,
        )
        logger.info("Email de refus/suggestions vidéo envoyé avec succès à %s (vidéo %s).", user.email, video.id)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email de suggestions vidéo à %s : %s", user.email, e, exc_info=True)
        return False


def send_new_message_email(destinataire_user, auteur_user, contenu_texte, conversation_id):
    """
    Envoie un email de notification au destinataire d'un nouveau message privé.
    Le contenu est déjà nettoyé (numéros masqués) car le save() du modèle Message
    s'en charge avant l'appel.
    """
    if not destinataire_user.email:
        logger.warning(
            "Pas d'email pour le destinataire %s (id=%s), notification de message ignorée.",
            destinataire_user.username, destinataire_user.pk
        )
        return False

    auteur_name = auteur_user.get_full_name() or auteur_user.first_name or auteur_user.username
    dest_name = destinataire_user.get_full_name() or destinataire_user.first_name or destinataire_user.username

    conversation_url = get_full_url(reverse("conversation_detail", kwargs={"conversation_id": conversation_id}))

    # Tronquer le contenu si trop long pour l'email
    contenu_apercu = contenu_texte[:300] if contenu_texte else "(fichier joint)"
    if contenu_texte and len(contenu_texte) > 300:
        contenu_apercu += "…"

    sujet = f"Nouveau message de {auteur_name} – Prof Chez Vous"

    message = f"""Bonjour {dest_name},

{auteur_name} vient de vous envoyer un message sur Prof Chez Vous :

« {contenu_apercu} »

Cliquez sur le lien ci-dessous pour répondre directement :
{conversation_url}

À très vite,
L'équipe Prof Chez Vous."""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[destinataire_user.email],
            fail_silently=False,
        )
        logger.info(
            "Email de nouveau message envoyé à %s (conv %s, auteur %s).",
            destinataire_user.email, conversation_id, auteur_user.pk
        )
        return True
    except Exception as e:
        logger.error(
            "Échec d'envoi de l'email de message à %s (conv %s) : %s",
            destinataire_user.email, conversation_id, e,
            exc_info=True,
        )
        return False

def send_essai_realise_email(parent_user, engagement):
    """
    Email envoyé au parent ou apprenant lorsque l'essai passe au statut ESSAI_REALISE.
    """
    import logging
    logger = logging.getLogger(__name__)
    if not parent_user.email:
        logger.warning("Aucun email pour %s (id=%s), notification de réalisation d'essai ignorée.", parent_user.username, parent_user.pk)
        return False

    dest_email = parent_user.email
    prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip() or "Votre professeur"
    prenom_destinataire = parent_user.first_name or "Cher(e) utilisateur"
    
    # Bouton d'officialisation
    from django.urls import reverse
    officialiser_url = get_full_url(reverse("finalisation_engagement", args=[engagement.id]))
    
    is_parent = hasattr(parent_user, 'parent')

    if is_parent:
        prenom_enfant = "votre enfant"
        if engagement.enfants_concernes.exists():
            prenom_enfant = engagement.enfants_concernes.first().prenom

        sujet = f"Comment s'est passé l'essai de {prenom_enfant} ? 🎓"
        message = f"""Bonjour {prenom_destinataire},

La séance d’essai de {prenom_enfant} avec {prof_name} s’est-elle bien déroulée ?

Si sa pédagogie vous convient, il est temps d’officialiser votre collaboration sur Prof Chez Vous pour débloquer l’espace de suivi pédagogique de {prenom_enfant}.

Ce que vous débloquez avec le Pass Access+ (2 500 FCFA / mois) :
- Un suivi clair après chaque séance : {prof_name} renseigne un bilan complet (notions travaillées, niveau de maîtrise, difficultés rencontrées et tâches à domicile).
- Une messagerie avancée : profitez d’échanges plus fluides avec le professeur autour de l’accompagnement de {prenom_enfant}.

💡 Remarque : La rémunération des cours est réglée directement au professeur selon ce que vous avez convenu ensemble, indépendamment du Pass Access+.

👉 Débloquer l’espace de suivi & officialiser la collaboration :
{officialiser_url}

L’équipe Prof Chez Vous"""
    else:
        sujet = "Comment s'est passé votre essai ? 🎓"
        message = f"""Bonjour {prenom_destinataire},

Votre séance d’essai avec {prof_name} s’est-elle bien déroulée ?

Si sa pédagogie vous convient, il est temps d’officialiser votre collaboration sur Prof Chez Vous pour débloquer votre espace de suivi pédagogique.

Ce que vous débloquez avec le Pass Access+ (2 500 FCFA / mois) :
- Un suivi clair après chaque séance : {prof_name} renseigne un bilan complet (notions travaillées, niveau de maîtrise, difficultés rencontrées et tâches à domicile).
- Une messagerie avancée : profitez d’échanges plus fluides avec votre professeur tout au long de votre accompagnement.

💡 Remarque : La rémunération des cours est réglée directement au professeur selon ce que vous avez convenu ensemble, indépendamment du Pass Access+.

👉 Débloquer votre espace de suivi & officialiser la collaboration :
{officialiser_url}

L’équipe Prof Chez Vous"""

    try:
        from django.core.mail import send_mail
        from django.conf import settings
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email d'essai réalisé envoyé avec succès à %s.", dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email d'essai réalisé à %s : %s", dest_email, e, exc_info=True)
        return False

    dest_email = parent_user.email
    prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip() or "Votre professeur"
    prenom_destinataire = parent_user.first_name or "Cher(e) utilisateur"
    
    # Bouton d'officialisation
    from django.urls import reverse
    officialiser_url = get_full_url(reverse("finalisation_engagement", args=[engagement.id]))
    
    is_parent = hasattr(parent_user, 'parent')

    if is_parent:
        prenom_enfant = "votre enfant"
        if engagement.enfants_concernes.exists():
            prenom_enfant = engagement.enfants_concernes.first().prenom

        sujet = "Votre essai est terminé : découvrez la suite sur Prof Chez Vous"
        message = f"""Bonjour {prenom_destinataire},

Votre séance d’essai avec {prof_name} a été réalisée. Si son approche pédagogique vous convient, vous pouvez désormais officialiser votre collaboration sur Prof Chez Vous.

🎁 Offrez à {prenom_enfant} un suivi pédagogique dans la durée !

En engageant officiellement le professeur sur la plateforme, vous débloquez son Cahier de Suivi Digital. Vous pourrez y consulter, après chaque séance, un bilan détaillé de sa progression, des notions abordées et des difficultés rencontrées.

Un moyen concret de mieux comprendre son évolution et de l’accompagner tout au long de son apprentissage.

👉 Officialiser ma collaboration :
{officialiser_url}

Nous restons à votre disposition si vous avez besoin d’aide pour la suite.

L’équipe Prof Chez Vous
Le bon professeur. Au bon moment."""
    else:
        sujet = "Et maintenant, comment poursuivre votre accompagnement sur Prof Chez Vous ?"
        message = f"""Bonjour {prenom_destinataire},

Votre séance d’essai avec {prof_name} est terminée. Si vous souhaitez poursuivre cet accompagnement, vous pouvez officialiser votre collaboration directement sur Prof Chez Vous.

🎁 Profitez d’un suivi personnalisé pour progresser durablement !

En engageant officiellement votre professeur sur la plateforme, vous débloquez votre Cahier de Suivi Digital. Après chaque séance, vous pourrez y retrouver un bilan de votre progression, les notions abordées et les points à améliorer.

De quoi mieux mesurer vos acquis et garder une trace de votre évolution au fil des cours.

👉 Officialiser ma collaboration :
{officialiser_url}

Bonne continuation dans vos apprentissages !

L’équipe Prof Chez Vous
Le bon professeur. Au bon moment."""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email d'essai réalisé envoyé avec succès à %s.", dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email d'essai réalisé à %s : %s", dest_email, e, exc_info=True)
        return False


def send_bilan_seance_email(seance_id):
    """
    Email envoyé automatiquement au parent ou apprenant lorsqu'un professeur
    enregistre un nouveau bilan de séance dans l'espace de suivi pédagogique.
    """
    import logging
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse
    from .models import Seance

    logger = logging.getLogger(__name__)
    try:
        seance = Seance.objects.select_related(
            "engagement",
            "engagement__professeur",
            "engagement__parent_apprenant",
        ).prefetch_related("engagement__enfants_concernes").get(id=seance_id)
    except Seance.DoesNotExist:
        logger.warning("send_bilan_seance_email: Séance #%s introuvable.", seance_id)
        return False

    engagement = seance.engagement
    parent_user = engagement.parent_apprenant
    if not parent_user or not parent_user.email:
        logger.warning("Aucun email pour le parent/apprenant de l'engagement #%s.", engagement.id)
        return False

    dest_email = parent_user.email
    prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip() or "Votre professeur"
    prenom_destinataire = parent_user.first_name or "Cher(e) utilisateur"
    date_str = format_date_fr(seance.date_seance)
    taux = int(round(float(seance.taux_maitrise_seance or 0)))
    bilan_url = get_full_url(reverse("detail_bilan_seance", args=[seance.id]))

    is_parent = hasattr(parent_user, "parent")

    if is_parent:
        prenom_enfant = "votre enfant"
        if engagement.enfants_concernes.exists():
            prenom_enfant = engagement.enfants_concernes.first().prenom

        sujet = f"Nouveau bilan de séance pour {prenom_enfant} ({engagement.matiere}) 📝"
        message = f"""Bonjour {prenom_destinataire},

{prof_name} vient de publier le bilan pédagogique de la séance du {date_str} avec {prenom_enfant} ({engagement.matiere}).

📊 Taux de maîtrise observé sur les notions de la séance : {taux}%

Vous pouvez dès maintenant consulter le détail complet (objectifs, notions abordées, difficultés éventuelles et tâches à domicile) et valider ce bilan en un clic :

👉 Consulter et valider le bilan de la séance :
{bilan_url}

Votre validation confirme votre suivi et encourage votre professeur dans son accompagnement régulier.

Cordialement,
L’équipe Prof Chez Vous"""
    else:
        sujet = f"Votre nouveau bilan de séance ({engagement.matiere}) 📝"
        message = f"""Bonjour {prenom_destinataire},

{prof_name} vient de publier votre bilan pédagogique pour la séance du {date_str} ({engagement.matiere}).

📊 Taux de maîtrise observé sur les notions de la séance : {taux}%

Vous pouvez dès maintenant consulter le détail complet (objectifs, notions abordées, points à consolider et exercices à faire) et valider cette séance :

👉 Consulter et valider mon bilan de séance :
{bilan_url}

Bonne progression !

Cordialement,
L’équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email de bilan de séance #%s envoyé avec succès à %s.", seance.id, dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi de l'email de bilan de séance #%s à %s : %s", seance.id, dest_email, e, exc_info=True)
        return False


def send_regularite_manquement_email(controle_id):
    """
    Email de rappel/sanction envoyé au professeur lorsqu'une semaine échue
    présente des bilans de séance manquants par rapport au contrat hebdomadaire.
    """
    import logging
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse
    from .models import ControleRegulariteSemaine

    logger = logging.getLogger(__name__)
    try:
        controle = ControleRegulariteSemaine.objects.select_related(
            "engagement",
            "engagement__parent_apprenant",
            "professeur",
            "professeur__user",
        ).prefetch_related("engagement__enfants_concernes").get(id=controle_id)
    except ControleRegulariteSemaine.DoesNotExist:
        logger.warning("send_regularite_manquement_email: Contrôle #%s introuvable.", controle_id)
        return False

    prof = controle.professeur
    dest_email = prof.email or (prof.user.email if prof.user else "")
    if not dest_email:
        logger.warning("Aucun email pour le professeur #%s.", prof.id)
        return False

    engagement = controle.engagement
    enfant = engagement.enfants_concernes.first()
    eleve_nom = enfant.prenom if enfant else (engagement.parent_apprenant.first_name or "votre élève")
    prof_prenom = prof.prenom or "Professeur"
    suivi_url = get_full_url(reverse("suivi_engagement", args=[engagement.id]))

    d_debut = controle.date_debut_semaine.strftime("%d/%m/%Y")
    d_fin = controle.date_fin_semaine.strftime("%d/%m/%Y")
    malus = abs(controle.points_impactes)

    sujet = f"⚠️ Bilan(s) manquant(s) : suivi pédagogique ({engagement.matiere} - {eleve_nom})"
    message = f"""Bonjour {prof_prenom},

Lors du contrôle hebdomadaire de régularité de votre accompagnement avec {eleve_nom} ({engagement.matiere}), nous avons constaté un écart par rapport au rythme convenu avec la famille :

📅 Période contrôlée : Semaine {controle.numero_semaine} (du {d_debut} au {d_fin})
📝 Bilans attendus : {controle.bilans_attendus} séance(s)
✅ Bilans enregistrés : {controle.bilans_realises} séance(s)
⚠️ Bilan(s) manquant(s) : {controle.bilans_manquants}

📉 Impact sur votre Score de Fiabilité : -{malus} points ont été déduits de votre score (actuellement {prof.score_fiabilite} pts), ce qui affecte votre classement dans les résultats de recherche.

Sur Prof Chez Vous, la régularité des comptes-rendus est essentielle pour rassurer les familles. Si ces séances ont bien eu lieu, merci de saisir les bilans correspondants sans tarder dans votre espace de suivi :

👉 Accéder à l'espace de suivi de {eleve_nom} :
{suivi_url}

*(Si un cours a été annulé ou reporté exceptionnellement par la famille, veillez à maintenir le suivi à jour dès la reprise.)*

Cordialement,
L’équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        controle.email_envoye = True
        controle.save(update_fields=["email_envoye"])
        logger.info("Email de manquement régularité #%s envoyé avec succès à %s.", controle.id, dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi email manquement régularité #%s : %s", controle.id, e, exc_info=True)
        return False


def send_nouvelle_condition_visibilite_email(teacher_profile, date_limite):
    """
    Email individuel envoyé aux professeurs validés pour leur annoncer
    l'obligation d'obtenir le badge « Formé au suivi pédagogique » avant date_limite.
    """
    import logging
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse

    logger = logging.getLogger(__name__)
    dest_email = teacher_profile.email or (teacher_profile.user.email if teacher_profile.user else "")
    if not dest_email:
        logger.warning("Aucun email pour le professeur #%s.", teacher_profile.id)
        return False

    name = f"{teacher_profile.prenom} {teacher_profile.nom}".strip() or (
        teacher_profile.user.first_name if teacher_profile.user else ""
    ) or "Professeur"
    formation_url = get_full_url(reverse("prof_formation_suivi"))
    cgu_url = get_full_url(reverse("cgu"))
    privacy_url = get_full_url(reverse("politique_confidentialite"))

    sujet = "[Important] Nouvelle condition de visibilité pour votre profil Prof Chez Vous"
    message = f"""Bonjour {name},

Depuis le lancement de Prof Chez Vous, nous travaillons à mettre en place un cadre qui favorise un accompagnement scolaire plus structuré et un meilleur suivi du travail réalisé avec les apprenants.

Dans cette dynamique, nous faisons évoluer les conditions de visibilité des profils sur la plateforme.

Désormais, l'obtention du badge « Formé au suivi pédagogique » devient obligatoire pour tout professeur souhaitant maintenir son profil visible auprès des familles.

Cette mesure répond à un objectif précis : nous assurer que chaque professeur présenté sur Prof Chez Vous maîtrise l'utilisation de notre espace de suivi pédagogique et peut renseigner correctement les bilans de séance.

Pour obtenir ce badge, il vous suffit de consulter les 2 courts guides illustrés mis à disposition (~5 minutes de lecture au total), puis de réussir une simulation pratique permettant de vérifier vos acquis.

Qu'est-ce que cela implique pour vous ?

Vous disposez jusqu'au {date_limite} pour effectuer ce parcours et obtenir votre badge.

Passé ce délai, les profils n'ayant pas obtenu le badge seront temporairement retirés des résultats de recherche et ne pourront plus être présentés aux nouvelles familles. Cette mesure ne désactive pas votre compte et ne remet pas en cause le suivi de vos éventuelles collaborations déjà en cours.

Dès l'obtention du badge, votre profil retrouvera automatiquement sa visibilité, sous réserve des autres conditions applicables.

Nous sommes conscients qu'il s'agit d'une évolution de nos exigences. Nous vous invitons à l'accueillir avec compréhension et à prendre les dispositions nécessaires pour vous mettre en conformité dans le délai prévu.

Cette démarche participe à la construction d'une plateforme plus fiable, dans laquelle les familles peuvent retrouver des professeurs capables d'assurer un suivi pédagogique régulier et structuré.

👉 Accéder à ma formation et obtenir mon badge :
{formation_url}

À noter : nos Conditions Générales d'Utilisation ({cgu_url}) et notre Politique de Confidentialité ({privacy_url}) ont également été mises à jour pour refléter ces évolutions.

Nous vous remercions pour votre engagement et votre contribution à l'évolution de Prof Chez Vous.

Cordialement,

L'équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email nouvelle condition visibilité envoyé avec succès à %s.", dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi email nouvelle condition visibilité à %s : %s", dest_email, e, exc_info=True)
        return False


def send_rappel_profil_incomplet_parent_email(parent, enfants_incomplets):
    """
    Email mensuel envoyé à un parent lorsqu'un ou plusieurs de ses enfants
    n'ont pas encore leurs difficultés principales et/ou objectifs renseignés.
    """
    import logging
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse

    logger = logging.getLogger(__name__)
    user = parent.user
    dest_email = user.email if user else ""
    if not dest_email or not enfants_incomplets:
        return False

    prenom_parent = user.first_name or parent.nom or "Cher parent"
    noms = [e.prenom.strip() for e in enfants_incomplets if e.prenom]
    if len(noms) == 1:
        prenoms_enfants = noms[0]
    elif len(noms) == 2:
        prenoms_enfants = f"{noms[0]} et {noms[1]}"
    elif len(noms) > 2:
        prenoms_enfants = ", ".join(noms[:-1]) + f" et {noms[-1]}"
    else:
        prenoms_enfants = "votre enfant"

    if len(enfants_incomplets) == 1:
        liens_edition = get_full_url(reverse("edit_enfant", args=[enfants_incomplets[0].id]))
    else:
        liens_edition = "\n".join(
            f"- {e.prenom} : {get_full_url(reverse('edit_enfant', args=[e.id]))}"
            for e in enfants_incomplets
        )

    sujet = f"Complétez le profil de {prenoms_enfants} pour un accompagnement encore plus efficace 🎯"
    message = f"""Bonjour {prenom_parent},

Sur Prof Chez Vous, nous veillons à ce que chaque professeur puisse aider votre enfant efficacement dès la toute première prise de contact.

Nous avons remarqué qu'il manque encore quelques informations essentielles sur le profil de {prenoms_enfants} (notamment les difficultés principales observées et les objectifs recherchés).

Pourquoi prendre 1 minute pour les renseigner ?
- Un gain de temps précieux : Les professeurs accèdent directement à la situation réelle de votre enfant avant même de vous contacter, ce qui évite les longues explications répétitives.
- Un accompagnement plus ciblé : Dès la séance d'essai, le répétiteur sait exactement sur quels blocages travailler et quels objectifs viser.

👉 Compléter le profil maintenant :
{liens_edition}

(Cela prend moins de 2 minutes et reste modifiable à tout moment.)

Cordialement,
L'équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email rappel profil enfant incomplet envoyé à %s.", dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi rappel profil enfant incomplet à %s : %s", dest_email, e, exc_info=True)
        return False


def send_rappel_profil_incomplet_apprenant_email(apprenant):
    """
    Email mensuel envoyé à un apprenant lorsque ses difficultés principales
    et/ou objectifs ne sont pas encore renseignés.
    """
    import logging
    from django.conf import settings
    from django.core.mail import send_mail
    from django.urls import reverse

    logger = logging.getLogger(__name__)
    user = apprenant.user
    dest_email = user.email if user else ""
    if not dest_email:
        return False

    prenom_apprenant = user.first_name or apprenant.nom or "Bonjour"
    lien_edition = get_full_url(reverse("apprenant_create_profile"))

    sujet = "Finalisez votre profil pour trouver le répétiteur idéal plus rapidement 🎯"
    message = f"""Bonjour {prenom_apprenant},

Vous souhaitez progresser efficacement avec un accompagnement adapté à votre rythme sur Prof Chez Vous.

En vérifiant votre fiche, nous avons constaté que vos difficultés principales et/ou vos objectifs ne sont pas encore renseignés.

Pourquoi ces informations font la différence ?
- Des échanges plus rapides et efficaces : Votre professeur comprend immédiatement les blocages qui vous ont amené à chercher un répétiteur, sans perdre de temps dans de longues discussions.
- Des cours sur-mesure dès le départ : Vos séances sont directement orientées vers les notions que vous voulez maîtriser et les résultats que vous souhaitez atteindre.

👉 Compléter mon profil en 1 minute :
{lien_edition}

À très vite sur Prof Chez Vous !
L'équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[dest_email],
            fail_silently=False,
        )
        logger.info("Email rappel profil apprenant incomplet envoyé à %s.", dest_email)
        return True
    except Exception as e:
        logger.error("Échec d'envoi rappel profil apprenant incomplet à %s : %s", dest_email, e, exc_info=True)
        return False


def send_bilan_seance_partage_email(partage):
    """Envoie par e-mail un lien de consultation d'un bilan de séance partagé."""
    from django.urls import reverse

    seance = partage.seance
    engagement = seance.engagement
    enfant = engagement.enfants_concernes.first()
    eleve_nom = enfant.prenom if enfant else (engagement.parent_apprenant.first_name or "l'élève")
    prof_name = f"{engagement.professeur.prenom} {engagement.professeur.nom}".strip() or "le professeur"
    partageur_nom = (
        partage.partage_par.get_full_name().strip()
        or partage.partage_par.first_name
        or "Un parent"
    )
    date_str = seance.date_seance.strftime("%d/%m/%Y")
    partage_url = get_full_url(reverse("bilan_seance_partage", args=[partage.token]))

    bloc_commentaire = ""
    if partage.commentaire:
        bloc_commentaire = f'\nMessage de {partageur_nom} :\n« {partage.commentaire} »\n'

    sujet = f"{partageur_nom} vous partage le bilan de séance de {eleve_nom} ({date_str})"
    message = f"""Bonjour,

{partageur_nom} vous a partagé le bilan de la séance de {engagement.matiere} du {date_str} pour {eleve_nom} (avec {prof_name}) sur Prof Chez Vous.
{bloc_commentaire}
👉 Consulter le bilan complet (lien valable 30 jours) :
{partage_url}

L’équipe Prof Chez Vous"""

    try:
        send_mail(
            subject=sujet,
            message=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[partage.email_destinataire],
            fail_silently=False,
        )
        logger.info("Email de partage bilan #%s envoyé à %s.", partage.id, partage.email_destinataire)
        return True
    except Exception as e:
        logger.error(
            "Échec d'envoi de l'email de partage bilan #%s à %s : %s",
            partage.id,
            partage.email_destinataire,
            e,
            exc_info=True,
        )
        return False
