"""Throwaway mailboxes (ADR-053): registrations from them are refused. A domain counts with its subdomains."""

DOMAINS = frozenset(
    """
    10minutemail.com 10minutemail.net 10minutemail.co.uk 10minutemail.de 10minmail.com 20minutemail.com
    33mail.com anonbox.net anonymbox.com burnermail.io byom.de crazymailing.com dayrep.com deadaddress.com
    discard.email discardmail.com discardmail.de disposableemailaddresses.com dispostable.com dropmail.me
    emailondeck.com emailtemporanea.net emltmp.com emailfake.com fakeinbox.com fakemail.net fakemailgenerator.com
    filzmail.com getairmail.com getnada.com nada.email guerrillamail.com guerrillamail.net guerrillamail.org
    guerrillamail.biz guerrillamail.de guerrillamailblock.com sharklasers.com grr.la spam4.me pokemail.net
    harakirimail.com incognitomail.org inboxbear.com inboxkitten.com jetable.org kasmail.com mailcatch.com
    maildrop.cc mailinator.com mailinator.net mailinator2.com mailinater.com mailnesia.com mailnull.com
    mailpoof.com mailsac.com mailtemp.net mail-temp.com mailtothis.com meltmail.com mintemail.com moakt.com
    mohmal.com mytemp.email mytrashmail.com no-spam.ws nowmymail.com one-time.email onetimemail.com
    owlymail.com rootfest.net spambog.com spambox.us spamgourmet.com spamex.com spaml.com spamfree24.org
    tafmail.com tempail.com tempemail.net temp-mail.org temp-mail.io temp-mail.ru tempmail.com tempmail.net
    tempmail.dev tempmail.plus tempmailo.com tempmailaddress.com tempinbox.com tempr.email tmail.ws tmpmail.org
    tmpmail.net tmpeml.com throwawaymail.com throwam.com trash-mail.com trashmail.com trashmail.de trashmail.net
    trashmail.me trashmail.io trbvm.com wegwerfmail.de wegwerfmail.net yopmail.com yopmail.fr yopmail.net
    cool.fr.nf jetable.fr.nf nospam.ze.tc nomail.xl.cx mega.zik.dj speed.1s.fr courriel.fr.nf moncourrier.fr.nf
    monemail.fr.nf monmail.fr.nf mailforspam.com mvrht.com mailbox52.ga zetmail.com vomoto.com fexpost.com
    fexbox.org mailna.co mailna.me luxusmail.org 1secmail.com 1secmail.net 1secmail.org esiix.com wwjmp.com
    xojxe.com yoggm.com kzccv.com qiott.com cuvox.de armyspy.com einrot.com fleckens.hu gustr.com jourrapide.com
    rhyta.com superrito.com teleworm.us emailnax.com linshiyouxiang.net bccto.me chacuo.net 027168.com
    tempmailer.com temporary-mail.net tempsky.com spamdecoy.net mailexpire.com easytrashmail.com
    emailtemp.org email-temp.com tempmail.us.com smailpro.com emailnator.com inboxes.com minuteinbox.com
    """.split()
)


def is_disposable(email: str) -> bool:
    domain = email.rsplit("@", 1)[-1].lower()
    parts = domain.split(".")
    return any(".".join(parts[i:]) in DOMAINS for i in range(len(parts) - 1))
