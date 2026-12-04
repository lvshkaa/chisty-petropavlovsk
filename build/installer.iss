; Установщик «Платежи» — ТОО «Чистый Петропавловск»
; Собирается командой build\build.bat

#define AppName "Платежи"
#ifndef AppVersion
  #define AppVersion "1.2.0"
#endif

[Setup]
AppId={{8C2F1E44-3B7A-4E0D-9A51-6F1D2C3B4A50}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=ТОО «Чистый Петропавловск»
DefaultDirName={autopf}\Platezhi
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\dist
#ifdef WithBase
OutputBaseFilename=Platezhi-Setup-{#AppVersion}-with-base
#else
OutputBaseFilename=Platezhi-Setup-{#AppVersion}
#endif
SetupIconFile=icon.ico
UninstallDisplayIcon={app}\Platezhi.exe
Compression=lzma2/max
SolidCompression=yes
PrivilegesRequired=admin
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[Types]
Name: "server"; Description: "Главный компьютер (сервер: база данных + проверка почты)"
Name: "client"; Description: "Рабочее место сотрудника (только ярлык программы)"

[Components]
Name: "server"; Description: "Сервер «Платежи»"; Types: server
Name: "client"; Description: "Ярлык программы"; Types: server client; Flags: fixed

[Files]
Source: "..\dist\PlatezhiServer\*"; DestDir: "{app}\server"; Components: server; Flags: recursesubdirs ignoreversion
Source: "..\dist\Platezhi.exe"; DestDir: "{app}"; Components: client; Flags: ignoreversion
#ifdef WithBase
; база клиента, перенесённая из Municipal Service (tools\go_live.py): кладётся только на новый компьютер —
; если база уже есть (обновление программы), она не трогается и при удалении программы не удаляется
Source: "golive\base.db"; DestDir: "{commonappdata}\Platezhi"; Components: server; Flags: onlyifdoesntexist uninsneveruninstall
#endif
Source: "..\demo\*.xlsx"; DestDir: "{app}\Примеры для проверки"; Components: server; Flags: ignoreversion
Source: "..\demo\*.pdf"; DestDir: "{app}\Примеры для проверки"; Components: server; Flags: ignoreversion

[Dirs]
; данные (база, выписки, копии) — доступны на запись всем пользователям компьютера
Name: "{commonappdata}\Platezhi"; Permissions: users-modify; Components: server
; папка сервера доступна на запись, чтобы программа могла обновить себя без запроса прав администратора
Name: "{app}\server"; Permissions: users-modify; Components: server

[Icons]
Name: "{commondesktop}\Платежи"; Filename: "{app}\Platezhi.exe"; IconFilename: "{app}\Platezhi.exe"
Name: "{group}\Платежи"; Filename: "{app}\Platezhi.exe"
Name: "{group}\Сервер «Платежи»"; Filename: "{app}\server\PlatezhiServer.exe"; Components: server
Name: "{group}\Папка с данными"; Filename: "{commonappdata}\Platezhi"; Components: server
Name: "{group}\Примеры файлов для проверки"; Filename: "{app}\Примеры для проверки"; Components: server
; сервер запускается сам при входе в Windows
Name: "{commonstartup}\Сервер «Платежи»"; Filename: "{app}\server\PlatezhiServer.exe"; Parameters: "--silent"; Components: server

[Run]
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Platezhi"""; Flags: runhidden; Components: server
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Platezhi"" dir=in action=allow protocol=TCP localport=8765 profile=private,domain"; Flags: runhidden; Components: server
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall add rule name=""Platezhi"" dir=in action=allow protocol=UDP localport=8766 profile=private,domain"; Flags: runhidden; Components: server
Filename: "{app}\server\PlatezhiServer.exe"; Description: "Запустить программу"; Flags: postinstall nowait skipifsilent; Components: server
Filename: "{app}\Platezhi.exe"; Description: "Открыть программу"; Flags: postinstall nowait skipifsilent shellexec; Components: not server

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im PlatezhiServer.exe"; Flags: runhidden; RunOnceId: "killserver"
Filename: "{sys}\netsh.exe"; Parameters: "advfirewall firewall delete rule name=""Platezhi"""; Flags: runhidden; RunOnceId: "delfw"

[Code]
var
  ServerPage: TInputQueryWizardPage;

procedure InitializeWizard;
begin
  ServerPage := CreateInputQueryPage(wpSelectComponents,
    'Адрес главного компьютера',
    'Обычно его указывать не нужно',
    'Программа сама найдёт главный компьютер в локальной сети. ' +
    'Если сеть сложная и автоматический поиск не сработает — впишите IP-адрес главного компьютера ' +
    '(он показан в меню значка «Платежи» возле часов на главном компьютере). Можно оставить пустым.');
  ServerPage.Add('IP-адрес (необязательно), например 192.168.1.10:', False);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = ServerPage.ID) and WizardIsComponentSelected('server');
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (Trim(ServerPage.Values[0]) <> '') then
    SaveStringToFile(ExpandConstant('{app}\server.txt'), Trim(ServerPage.Values[0]), False);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  // при обновлении останавливаем работающий сервер, данные при этом не затрагиваются
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/f /im PlatezhiServer.exe', '', SW_HIDE, ewWaitUntilTerminated, Code);
  Result := '';
end;
