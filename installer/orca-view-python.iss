; ORCA View（Python 主线）— 通用安装程序「壳」（Inno Setup 6）
; 作用：把任意版本的便携目录版（build\ORCA-View.exe + build\_internal\）包装成可安装形式。
; 安装界面包含：安装路径选择（默认）、ORCA 安装地址输入（可选）、把 ov 命令写入用户 PATH。
;
; 编译：iscc /DAppVersion=1.0.0 installer\orca-view-python.iss
;      或用 installer\build_installer.ps1 自动读取 VERSION 并编译。

#ifndef AppVersion
  #define AppVersion "1.0.1"
#endif

[Setup]
AppId={{3F1A6B2C-8E4D-4A7E-9C5B-1D2E3F4A5B6C}
AppName=ORCA View
AppVersion={#AppVersion}
AppVerName=ORCA View {#AppVersion}
AppPublisher=ORCA View Open Source Contributors
SetupIconFile=..\assets\orca_view.ico
UninstallDisplayIcon={app}\ORCA-View.exe
DefaultDirName={autopf}\ORCA View
DefaultGroupName=ORCA View
AllowNoIcons=yes
OutputDir=..\build
OutputBaseFilename=ORCA-View-{#AppVersion}-win64-setup
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesAssociations=yes
ChangesEnvironment=yes
PrivilegesRequired=admin
WizardStyle=modern

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务:"
Name: "assocfiles"; Description: "关联量子化学文件类型 (.out / .inp / .xyz / .molden / .cube / .gbw / .hess / .com / .log / .cif / .mol / .sdf)"; GroupDescription: "附加任务:"
Name: "addpath"; Description: "把 ov 命令加入环境变量 PATH（可在任意终端用 ov 打开文件）"; GroupDescription: "附加任务:"; Flags: checkedonce

[Files]
Source: "..\build\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "ov.cmd"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\ORCA View"; Filename: "{app}\ORCA-View.exe"
Name: "{group}\卸载 ORCA View"; Filename: "{uninstallexe}"
Name: "{autodesktop}\ORCA View"; Filename: "{app}\ORCA-View.exe"; Tasks: desktopicon

[Registry]
; 文件关联（可选）
Root: HKA; Subkey: "Software\Classes\ORCAView.Document\shell\open\command"; ValueType: string; ValueData: """{app}\ORCA-View.exe"" ""%1"""; Flags: uninsdeletekey; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.out"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.inp"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.xyz"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.molden"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.cube"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.gbw"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.hess"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.com"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.log"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.cif"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.mol"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles
Root: HKA; Subkey: "Software\Classes\.sdf"; ValueType: string; ValueData: "ORCAView.Document"; Tasks: assocfiles

[Run]
Filename: "{app}\ORCA-View.exe"; Description: "立即启动 ORCA View"; Flags: nowait postinstall skipifsilent

[Code]
var
  OrcaDirPage: TInputDirWizardPage;

const
  WM_SETTINGCHANGE = $1A;
  HWND_BROADCAST = $FFFF;
  SMTO_ABORTIFHUNG = $0002;

procedure InitializeWizard();
begin
  OrcaDirPage := CreateInputDirPage(
    wpSelectDir,
    'ORCA 安装目录',
    '指定 ORCA 程序所在目录（可选）',
    'ORCA View 需要调用 ORCA 程序（orca.exe / orca_2mkl.exe）来完成格点生成、molden 转换与作业提交。' + #13#10 +
    '如果不填写，可在安装后随时在软件内「工具 → 设置 ORCA 安装目录」中指定。',
    False,
    'ORCA');
  OrcaDirPage.Add('ORCA 安装目录（可选，留空跳过）:');
  OrcaDirPage.Values[0] := '';
end;

function BroadcastEnvChange(): Boolean;
var
  Ret: DWORD;
begin
  SendMessageTimeout(HWND_BROADCAST, WM_SETTINGCHANGE, 0, 0,
    SMTO_ABORTIFHUNG, 5000, Ret);
  Result := True;
end;

procedure AddAppDirToUserPath();
var
  Path: string;
  AppDir: string;
begin
  AppDir := ExpandConstant('{app}');
  if not RegQueryStringValue(HKCU, 'Environment', 'Path', Path) then
    Path := '';
  if Pos(Uppercase(AppDir), Uppercase(Path)) = 0 then begin
    if Path <> '' then
      Path := Path + ';';
    Path := Path + AppDir;
    RegWriteStringValue(HKCU, 'Environment', 'Path', Path);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then begin
    if WizardIsTaskSelected('addpath') then
      AddAppDirToUserPath();
    if OrcaDirPage.Values[0] <> '' then
      RegWriteStringValue(HKCU, 'Environment', 'ORCA_PATH', OrcaDirPage.Values[0]);
    BroadcastEnvChange();
  end;
end;
