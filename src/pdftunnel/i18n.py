"""The texts of the pages and of the panel, in English and Spanish.

One dictionary per language with the same keys; a test checks that they match. A text that is
missing in Spanish falls back to English.
"""

from pdftunnel.config.schema import Language

TEXTS: dict[Language, dict[str, str]] = {
    Language.EN: {
        "listing.empty": "This folder is empty.",
        "listing.folder": "Folder",
        "listing.above": "Up one folder",
        "page.video": "Video",
        "page.empty": "Nothing published yet.",
        "page.links": "Links",
        "page.login": "login",
        "page.pinned": "Pinned",
        "panel.title": "pdftunnel panel",
        "panel.nav.documents": "Documents",
        "panel.nav.log": "Log",
        "panel.signout": "Sign out",
        "panel.language.switch": "Español",
        "panel.login.title": "Sign in",
        "panel.login.password": "Password",
        "panel.login.submit": "Sign in",
        "panel.login.wrong": "That is not the password.",
        "panel.login.wait": "Too many wrong passwords. Try again in {minutes} min.",
        "panel.login.busy": "Too many sign-ins at the same time. Try again in a moment.",
        "panel.documents.none": "No documents yet.",
        "panel.documents.list_page": "List page",
        "panel.documents.problems": "With problems",
        "panel.state.on": "On",
        "panel.state.off": "Off",
        "panel.state.broken": "Broken",
        "panel.listed": "On the list page",
        "panel.unlisted": "Not listed",
        "panel.by_hand": "Made by hand",
        "panel.access": "Needs a Cloudflare login",
        "panel.file_missing": "The file is missing",
        "panel.pinned": "Pinned",
        "panel.opens": "Opens",
        "panel.opens.meaning": (
            "Requests for the whole file that reached pdftunnel. With Cloudflare's cache on, "
            "repeated views within the cache time ({seconds} s) are answered by Cloudflare and "
            "are not counted."
        ),
        "panel.document.back": "All documents",
        "panel.document.link": "Link",
        "panel.document.copy": "Copy the link",
        "panel.document.copied": "Copied",
        "panel.field.host": "Public name",
        "panel.field.address": "Address",
        "panel.field.file": "File",
        "panel.field.folder": "Folder",
        "panel.field.filename": "File name the reader sees",
        "panel.field.disposition": "How it opens",
        "panel.field.inline": "In the browser",
        "panel.field.attachment": "As a download",
        "panel.field.description": "Short description",
        "panel.field.video": "Video link",
        "panel.field.listed": "On the list page",
        "panel.field.enabled": "Switched on",
        "panel.field.size": "Size",
        "panel.field.date": "Date",
        "panel.field.created": "Created",
        "panel.field.updated": "Changed",
        "panel.field.problem": "Problem",
        "panel.yes": "Yes",
        "panel.no": "No",
        "panel.log.title": "What was done",
        "panel.log.none": "Nothing yet.",
        "panel.log.action.login": "Signed in",
        "panel.log.action.login_failed": "Wrong password",
        "panel.log.action.logout": "Signed out",
        "panel.log.action.create": "Uploaded",
        "panel.log.action.update": "Settings changed",
        "panel.log.action.replace": "File replaced",
        "panel.log.action.enable": "Switched on",
        "panel.log.action.disable": "Switched off",
        "panel.log.action.delete": "Moved to the trash",
        "panel.log.action.restore": "Brought back",
        "panel.log.action.purge": "Removed for good",
        "panel.log.action.pin": "Pinned",
        "panel.log.action.unpin": "Unpinned",
        "panel.nav.new": "New",
        "panel.more": "More options",
        "panel.nav.trash": "Trash",
        "panel.new.title": "New document",
        "panel.new.submit": "Upload",
        "panel.field.title": "Title",
        "panel.field.pdf": "The PDF",
        "panel.field.pdf.limit": "Up to {megabytes} MB.",
        "panel.field.address.secret": "Make a secret address",
        "panel.field.address.typed": "I type the address",
        "panel.field.filename.hint": "Empty: the file's own name.",
        "panel.field.listed.hint": (
            "Ticked: on the list page, and open to search engines. A secret address stops "
            "being secret there."
        ),
        "panel.save": "Save",
        "panel.replace.title": "Replace the file",
        "panel.replace.submit": "Replace",
        "panel.replace.by_hand": (
            "This file is not a PDF. It was put there by hand, and it is replaced by hand."
        ),
        "panel.actions.title": "More",
        "panel.secret.submit": "New secret address",
        "panel.enable.submit": "Switch on",
        "panel.disable.submit": "Switch off",
        "panel.pin.submit": "Pin to the top",
        "panel.unpin.submit": "Unpin",
        "panel.delete.submit": "Move to the trash",
        "panel.trash.none": "The trash is empty.",
        "panel.trash.kind.document": "Document",
        "panel.trash.kind.file": "Replaced file",
        "panel.trash.kind.unknown": "Not an entry the panel made",
        "panel.trash.deleted": "Deleted",
        "panel.trash.removed_on": "Removed for good on",
        "panel.trash.restore": "Bring back",
        "panel.trash.purge": "Remove now",
        "panel.done.created": "The document is published. This is its link.",
        "panel.done.saved": "Saved.",
        "panel.done.replaced": (
            "The file was replaced. Cloudflare may still show the old file for up to "
            "{minutes} minutes."
        ),
        "panel.done.secret": "The document has a new address. The old one no longer works.",
        "panel.done.enabled": "Switched on.",
        "panel.done.disabled": 'Switched off: its address answers "not found".',
        "panel.done.pinned": "Pinned: it is now the first one on the list page.",
        "panel.done.unpinned": "No longer pinned.",
        "panel.done.deleted": "Moved to the trash.",
        "panel.done.restored": "Brought back.",
        "panel.done.restored_off": (
            "Brought back switched off: another document has its address now."
        ),
        "panel.done.purged": "Removed for good.",
        "panel.error.check": "Look at the fields marked below. The file was not uploaded.",
        "panel.error.form": "The form could not be read. Try again.",
        "panel.error.forged": "This page is too old. Open it again and try once more.",
        "panel.error.file": "Choose a PDF file.",
        "panel.error.not_pdf": "This is not a PDF.",
        "panel.error.too_big": "The file is larger than {megabytes} MB.",
        "panel.error.stalled": "The upload stopped arriving and was not stored. Try again.",
        "panel.error.store": "The file could not be stored on the server. Nothing was changed.",
        "panel.error.title": "A title of 1 to 120 characters, on one line.",
        "panel.error.host": "Choose one of the public names.",
        "panel.error.address": (
            "An address starts with / and has no ?, # or empty parts; /healthz, /api and "
            "/_pdftunnel are taken by pdftunnel."
        ),
        "panel.error.address_taken": (
            "Another document that is switched on has this address: {other}."
        ),
        "panel.error.filename": "A plain file name, without slashes or quotes.",
        "panel.error.disposition": "Choose how it opens.",
        "panel.error.description": "One line of up to 200 characters.",
        "panel.error.video": "An address that starts with https://, up to 500 characters.",
        "panel.error.id_taken": "A document with this id is already there.",
        "panel.error.no_document": "Its document is not there: bring the document back first.",
        "panel.error.pin_limit": (
            "At most {limit} documents can be pinned. Pinned now: {titles}. Unpin one first."
        ),
        "panel.error.pin_off_page": (
            "Only a document that is on a list page can be pinned: switched on, with the tick "
            '"On the list page", under a public name that has a list page.'
        ),
    },
    Language.ES: {
        "listing.empty": "Esta carpeta está vacía.",
        "listing.folder": "Carpeta",
        "listing.above": "Subir una carpeta",
        "page.video": "Vídeo",
        "page.empty": "Aún no hay nada publicado.",
        "page.links": "Enlaces",
        "page.login": "acceso",
        "page.pinned": "Fijado",
        "panel.title": "Panel de pdftunnel",
        "panel.nav.documents": "Documentos",
        "panel.nav.log": "Registro",
        "panel.signout": "Cerrar sesión",
        "panel.language.switch": "English",
        "panel.login.title": "Iniciar sesión",
        "panel.login.password": "Contraseña",
        "panel.login.submit": "Entrar",
        "panel.login.wrong": "Esa no es la contraseña.",
        "panel.login.wait": (
            "Demasiadas contraseñas incorrectas. Vuelve a intentarlo dentro de {minutes} min."
        ),
        "panel.login.busy": (
            "Demasiados intentos de entrada a la vez. Vuelve a intentarlo en un momento."
        ),
        "panel.documents.none": "Aún no hay documentos.",
        "panel.documents.list_page": "Página de lista",
        "panel.documents.problems": "Con problemas",
        "panel.state.on": "Activado",
        "panel.state.off": "Desactivado",
        "panel.state.broken": "Roto",
        "panel.listed": "En la página de lista",
        "panel.unlisted": "No listado",
        "panel.by_hand": "Hecho a mano",
        "panel.access": "Requiere acceso de Cloudflare",
        "panel.file_missing": "Falta el archivo",
        "panel.pinned": "Fijado",
        "panel.opens": "Aperturas",
        "panel.opens.meaning": (
            "Peticiones del archivo completo que llegaron a pdftunnel. Con la caché de "
            "Cloudflare activa, las visitas repetidas dentro del tiempo de caché ({seconds} s) "
            "las responde Cloudflare y no se cuentan."
        ),
        "panel.document.back": "Todos los documentos",
        "panel.document.link": "Enlace",
        "panel.document.copy": "Copiar el enlace",
        "panel.document.copied": "Copiado",
        "panel.field.host": "Nombre público",
        "panel.field.address": "Dirección",
        "panel.field.file": "Archivo",
        "panel.field.folder": "Carpeta",
        "panel.field.filename": "Nombre que ve el lector",
        "panel.field.disposition": "Cómo se abre",
        "panel.field.inline": "En el navegador",
        "panel.field.attachment": "Como descarga",
        "panel.field.description": "Descripción breve",
        "panel.field.video": "Enlace del vídeo",
        "panel.field.listed": "En la página de lista",
        "panel.field.enabled": "Activado",
        "panel.field.size": "Tamaño",
        "panel.field.date": "Fecha",
        "panel.field.created": "Creado",
        "panel.field.updated": "Modificado",
        "panel.field.problem": "Problema",
        "panel.yes": "Sí",
        "panel.no": "No",
        "panel.log.title": "Lo que se ha hecho",
        "panel.log.none": "Nada todavía.",
        "panel.log.action.login": "Sesión iniciada",
        "panel.log.action.login_failed": "Contraseña incorrecta",
        "panel.log.action.logout": "Sesión cerrada",
        "panel.log.action.create": "Subido",
        "panel.log.action.update": "Ajustes cambiados",
        "panel.log.action.replace": "Archivo sustituido",
        "panel.log.action.enable": "Activado",
        "panel.log.action.disable": "Desactivado",
        "panel.log.action.delete": "Movido a la papelera",
        "panel.log.action.restore": "Recuperado",
        "panel.log.action.purge": "Eliminado del todo",
        "panel.log.action.pin": "Fijado",
        "panel.log.action.unpin": "Desfijado",
        "panel.nav.new": "Nuevo",
        "panel.more": "Más opciones",
        "panel.nav.trash": "Papelera",
        "panel.new.title": "Nuevo documento",
        "panel.new.submit": "Subir",
        "panel.field.title": "Título",
        "panel.field.pdf": "El PDF",
        "panel.field.pdf.limit": "Hasta {megabytes} MB.",
        "panel.field.address.secret": "Crear una dirección secreta",
        "panel.field.address.typed": "Escribo yo la dirección",
        "panel.field.filename.hint": "Vacío: el nombre del propio archivo.",
        "panel.field.listed.hint": (
            "Marcado: aparece en la página de lista y los buscadores pueden encontrarlo. Una "
            "dirección secreta deja de serlo ahí."
        ),
        "panel.save": "Guardar",
        "panel.replace.title": "Sustituir el archivo",
        "panel.replace.submit": "Sustituir",
        "panel.replace.by_hand": (
            "Este archivo no es un PDF. Se puso a mano, y se sustituye a mano."
        ),
        "panel.actions.title": "Más",
        "panel.secret.submit": "Nueva dirección secreta",
        "panel.enable.submit": "Activar",
        "panel.disable.submit": "Desactivar",
        "panel.pin.submit": "Fijar",
        "panel.unpin.submit": "Desfijar",
        "panel.delete.submit": "Mover a la papelera",
        "panel.trash.none": "La papelera está vacía.",
        "panel.trash.kind.document": "Documento",
        "panel.trash.kind.file": "Archivo sustituido",
        "panel.trash.kind.unknown": "No es una entrada creada por el panel",
        "panel.trash.deleted": "Borrado",
        "panel.trash.removed_on": "Se elimina del todo el",
        "panel.trash.restore": "Recuperar",
        "panel.trash.purge": "Eliminar ahora",
        "panel.done.created": "El documento está publicado. Este es su enlace.",
        "panel.done.saved": "Guardado.",
        "panel.done.replaced": (
            "El archivo se ha sustituido. Cloudflare puede seguir mostrando el anterior hasta "
            "{minutes} minutos."
        ),
        "panel.done.secret": "El documento tiene una dirección nueva. La anterior ya no funciona.",
        "panel.done.enabled": "Activado.",
        "panel.done.disabled": "Desactivado: su dirección responde «no encontrado».",
        "panel.done.pinned": "Fijado: ahora es el primero de la página de lista.",
        "panel.done.unpinned": "Ya no está fijado.",
        "panel.done.deleted": "Movido a la papelera.",
        "panel.done.restored": "Recuperado.",
        "panel.done.restored_off": (
            "Recuperado, pero desactivado: otro documento tiene ahora su dirección."
        ),
        "panel.done.purged": "Eliminado del todo.",
        "panel.error.check": "Revisa los campos marcados. El archivo no se ha subido.",
        "panel.error.form": "No se ha podido leer el formulario. Inténtalo de nuevo.",
        "panel.error.forged": "Esta página es demasiado antigua. Ábrela otra vez e inténtalo.",
        "panel.error.file": "Elige un archivo PDF.",
        "panel.error.not_pdf": "Esto no es un PDF.",
        "panel.error.too_big": "El archivo pesa más de {megabytes} MB.",
        "panel.error.stalled": (
            "La subida se ha quedado a medias y no se ha guardado. Inténtalo de nuevo."
        ),
        "panel.error.store": (
            "No se ha podido guardar el archivo en el servidor. No ha cambiado nada."
        ),
        "panel.error.title": "Un título de 1 a 120 caracteres, en una línea.",
        "panel.error.host": "Elige uno de los nombres públicos.",
        "panel.error.address": (
            "Una dirección empieza por / y no lleva ?, # ni partes vacías; /healthz, /api y "
            "/_pdftunnel son de pdftunnel."
        ),
        "panel.error.address_taken": "Otro documento activado tiene esta dirección: {other}.",
        "panel.error.filename": "Un nombre de archivo sencillo, sin barras ni comillas.",
        "panel.error.disposition": "Elige cómo se abre.",
        "panel.error.description": "Una línea de hasta 200 caracteres.",
        "panel.error.video": "Una dirección que empiece por https://, hasta 500 caracteres.",
        "panel.error.id_taken": "Ya hay un documento con este identificador.",
        "panel.error.no_document": "Su documento no está: recupera primero el documento.",
        "panel.error.pin_limit": (
            "Se pueden fijar {limit} documentos como máximo. Fijados ahora: {titles}. "
            "Desfija uno primero."
        ),
        "panel.error.pin_off_page": (
            "Solo se puede fijar un documento que está en una página de lista: activado, con "
            "la marca «En la página de lista», en un nombre público que tiene página de lista."
        ),
    },
}


def words(language: Language) -> dict[str, str]:
    """Every text in `language`, with English where a translation is missing."""
    return {**TEXTS[Language.EN], **TEXTS.get(language, {})}
