"""Notificaciones de Windows (toasts) sin dependencias: PowerShell + WinRT."""
from __future__ import annotations

import os
import subprocess
from xml.sax.saxutils import escape

# AppUserModelID de PowerShell: siempre está registrado, así el toast sale sin instalar nada.
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"

_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] > $null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] > $null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
__XML__
'@)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('__APP__').Show($toast)
"""


def notificar(titulo: str, texto: str = "", enlace: str | None = None) -> bool:
    """Muestra un aviso de Windows. enlace: URL que se abre al pulsarlo (p. ej. la app de escritorio)."""
    if os.name != "nt" or os.environ.get("DUENDE_SIN_AVISOS"):
        return False
    lanzar = f' activationType="protocol" launch="{escape(enlace)}"' if enlace else ""
    xml = (f'<toast{lanzar}><visual><binding template="ToastGeneric">'
           f'<text>{escape(titulo[:120])}</text><text>{escape(texto[:300])}</text>'
           f'</binding></visual><audio src="ms-winsoundevent:Notification.Default"/></toast>')
    script = _SCRIPT.replace("__XML__", xml).replace("__APP__", APP_ID)
    try:
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True
    except Exception:
        return False
