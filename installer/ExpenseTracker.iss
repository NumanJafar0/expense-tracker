; Inno Setup 6 script for Expense Tracker. Built by build.bat (which first writes build\app_info.iss
; from app_info.py, so the version and credits live in one place).
;
; User data lives in Documents\Expense Tracker. This installer never reads, changes or deletes it:
; nothing below refers to that folder, and the uninstaller only removes what it installed.

#include "..\build\app_info.iss"
#define AppExeName AppName + ".exe"

[Setup]
; Fixed forever: lets future versions upgrade this installation in place. Never change it.
AppId={{846C9CB8-57D1-492A-B26A-198044CB3209}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
AppCopyright={#AppCopyright}
AppComments={#AppDescription}
VersionInfoVersion={#AppVersion}
VersionInfoProductVersion={#AppVersion}
VersionInfoCompany={#AppPublisher}
VersionInfoCopyright={#AppCopyright}
VersionInfoDescription={#AppName} Setup
VersionInfoProductName={#AppName}

DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=no
DisableWelcomePage=no
DisableReadyPage=no
LicenseFile=..\LICENSE
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

WizardStyle=modern
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}

OutputDir=..\release
OutputBaseFilename=Expense-Tracker-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes

; If the app is open, Setup and Uninstall show "please close Expense Tracker" and wait for the
; user (Retry / Cancel). It is never closed or killed automatically.
AppMutex=ExpenseTrackerAppMutex,Global\ExpenseTrackerAppMutex
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%n{#AppDescription}.%n%nMade by {#AppPublisher}.%n%nIt is recommended that you close all other applications before continuing.
SetupAppRunningError=Setup has detected that %1 is currently running.%n%nPlease close it (your expenses are saved automatically), then click OK to continue, or Cancel to exit.
UninstallAppRunningError=Uninstall has detected that %1 is currently running.%n%nPlease close it (your expenses are saved automatically), then click OK to continue, or Cancel to exit.
UninstalledAll=%1 was successfully removed from your computer.%n%nYour expenses and backups in Documents\Expense Tracker were kept. Delete that folder yourself if you no longer need them.

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional shortcuts:"

[InstallDelete]
; On upgrade, clear the previous version's program libraries (inside the install folder only).
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "{#AppDescription}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "{#AppDescription}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent runasoriginaluser
