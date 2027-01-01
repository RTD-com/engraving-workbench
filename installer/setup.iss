; A119 generated setup definition. Build with a reviewed, pinned Unicode Inno
; Setup compiler. Managed program assets are never owned by Inno's generic
; uninstall log; the application manager performs exact manifest removal.
; @A119_DEFINES@
[Setup]
AppId=EngravingWorkbench.A119
AppName=森鑫墨琢 SenxinCraft
AppVersion={#ProductVersion}
AppVerName=森鑫墨琢 SenxinCraft 版本 {#ProductVersion}
AppPublisher=SenxinCraft
DefaultDirName={localappdata}\Engraving Workbench Program
CreateAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
MinVersion=10.0.22000
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
Uninstallable=no
CreateUninstallRegKey=no
CloseApplications=no
RestartApplications=no
AlwaysRestart=no
OutputBaseFilename=EngravingWorkbench-Setup-{#ProductVersion}-win-x64
OutputDir=output
SetupIconFile=app.ico
Compression=lzma2
SolidCompression=no
WizardStyle=modern

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"

[Messages]
ButtonNext=下一步(&N) >
ButtonBack=< 上一步(&B)
ButtonInstall=安装(&I)
ButtonFinish=完成(&F)
ButtonCancel=取消
ButtonBrowse=浏览(&R)...
ButtonWizardBrowse=浏览(&R)...
ButtonNewFolder=新建文件夹(&M)
ButtonOK=确定
ButtonYes=是(&Y)
ButtonNo=否(&N)
BrowseDialogTitle=选择文件夹
BrowseDialogLabel=请选择文件夹，然后点击“确定”。
SetupWindowTitle=安装 - %1
WelcomeLabel1=欢迎使用 [name] 安装向导
WelcomeLabel2=本向导将在您的计算机上安装 [name/ver]。
WizardReady=准备安装
ReadyLabel1=已准备好在此计算机上安装 [name]。
ReadyLabel2a=请核对下方的版本、程序目录和工作区。点击“安装”继续，或点击“上一步”修改。
ReadyLabel2b=请核对下方信息，点击“安装”继续。
WizardPreparing=正在准备安装
PreparingDesc=正在核对 [name] 的安装材料和目标目录，请稍候。
WizardInstalling=正在安装
InstallingLabel=正在安装 [name]，请稍候。
FinishedHeadingLabel=[name] 安装完成
FinishedLabel=安装向导已完成 [name] 的安装。
FinishedLabelNoIcons=安装向导已完成 [name] 的安装。
ClickFinish=点击“完成”退出安装向导。
ExitSetupTitle=退出安装
ExitSetupMessage=安装尚未完成。如果现在退出，将不会安装程序。%n%n确定要退出安装吗？

[Files]
; @A119_FILES@

[Code]
var
  DestPage, WorkPage: TInputDirWizardPage;
  OptionsPage: TInputOptionWizardPage;
  Completed: Boolean;

function QuoteArg(Value: String): String;
begin
  if (Value = '') or (Pos('"', Value) > 0) or (Value[Length(Value)] = '\') then
    RaiseException('请输入普通绝对目录，不使用引号或末尾反斜杠。');
  Result := '"' + Value + '"';
end;

procedure InitializeWizard;
begin
  DestPage := CreateInputDirPage(wpWelcome, '选择安装位置', '仅使用当前用户可写的独立 NTFS 本地目录',
    '可以选择非系统盘；安装程序不会擅自切换目录。', False, '');
  DestPage.Add('程序目录：');
  DestPage.Values[0] := ExpandConstant('{localappdata}\Engraving Workbench Program');
  WorkPage := CreateInputDirPage(DestPage.ID, '选择独立工作区', '选择已存在的工程目录',
    '安装不会修改工程、恢复记录或其他应用。MCP 使用同一明确工作区。', False, '');
  WorkPage.Add('工作区：');
  WorkPage.Values[0] := '';
  OptionsPage := CreateInputOptionPage(WorkPage.ID, '桌面快捷方式', '选择首装时是否建立快捷方式',
    '升级会保留已登记快捷方式；不会覆盖其他同名文件。', False, False);
  OptionsPage.Add('建立当前用户桌面快捷方式');
  OptionsPage.Values[0] := True;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = DestPage.ID) and (DestPage.Values[0] = '') then
  begin
    MsgBox('请选择明确的安装目录。', mbError, MB_OK);
    Result := False;
  end;
  if (CurPageID = WorkPage.ID) and not DirExists(WorkPage.Values[0]) then
  begin
    MsgBox('请选择已经存在的独立工作区。', mbError, MB_OK);
    Result := False;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo,
  MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := '产品版本：{#ProductVersion}' + NewLine +
    '程序目录：' + DestPage.Values[0] + NewLine +
    '工作区：' + WorkPage.Values[0] + NewLine +
    '所有运行环境随程序提供，不需要另装 Python 或 Codex。' + NewLine +
    '点击安装才会检查、创建独立程序目录、核对并启用版本；不会覆盖用户工程。';
  if OptionsPage.Values[0] then Result := Result + NewLine + '创建桌面快捷方式（升级保留已有登记）。'
  else Result := Result + NewLine + '首装不创建桌面快捷方式。';
end;

procedure VerifyBootstrap;
begin
  // @A119_VERIFY@
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
  Choice, Params: String;
begin
  Result := '';
  NeedsRestart := False;
  if Completed then exit;
  { No installation or registry writes occur before the user's Install click. }
  try
    if WizardSilent then begin Result := '本候选仅支持交互确认安装。'; exit; end;
    ExtractTemporaryFiles('{tmp}\bootstrap\*');
    ExtractTemporaryFile('bundle.json');
    ExtractTemporaryFile('candidate.zip');
    ExtractTemporaryFile('runtime.zip');
    ExtractTemporaryFile('runtime-manifest.json');
    VerifyBootstrap;
    if OptionsPage.Values[0] then Choice := 'yes' else Choice := 'no';
    Params := '-I -S -B -X utf8 ' + QuoteArg(ExpandConstant('{tmp}\bootstrap\a119_candidate.py')) +
      ' install --bundle ' + QuoteArg(ExpandConstant('{tmp}\bundle.json')) +
      ' --sha256 {#BundleSHA} --root ' + QuoteArg(DestPage.Values[0]) +
      ' --workspace ' + QuoteArg(WorkPage.Values[0]) + ' --desktop-shortcut ' + Choice + ' --confirmed';
    if not Exec(ExpandConstant('{tmp}\bootstrap\python.exe'), Params, ExpandConstant('{tmp}\bootstrap'),
                SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    begin
      Result := '未核实安装完成。请核对当前系统、所选位置、容量、正在使用的版本与安装资源。程序不会自动换盘、强行覆盖或关闭其他应用。';
      exit;
    end;
    Completed := True;
  except
    Result := '预备文件或安装参数无法核实，本次未确认安装成功。';
  end;
end;
