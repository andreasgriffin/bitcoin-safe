; Resolve the method for the selected installation directory before replacing files.
Function ResolveInstallMethod
  StrCpy $InstallMethod ""
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/INSTALLMETHOD=" $1
  ${IfNot} ${Errors}
    ${If} $1 S== "winget"
    ${OrIf} $1 S== "chocolatey"
    ${OrIf} $1 S== "windows_setup"
      StrCpy $InstallMethod $1
    ${EndIf}
  ${EndIf}
  ; An unmarked invocation may be a package-manager upgrade. Preserve a known
  ; managed channel unless this invocation explicitly selects another channel.
  ${If} $InstallMethod == ""
    ${If} ${FileExists} "$INSTDIR\${INSTALL_METHOD_MARKER}"
      ClearErrors
      FileOpen $0 "$INSTDIR\${INSTALL_METHOD_MARKER}" r
      ${If} ${Errors}
        StrCpy $InstallMethod "unknown"
      ${Else}
        ClearErrors
        FileRead $0 $1
        ${If} ${Errors}
          StrCpy $1 ""
        ${Else}
          ClearErrors
          FileRead $0 $2
          ${IfNot} ${Errors}
            StrCpy $1 ""
          ${EndIf}
        ${EndIf}
        FileClose $0
        ${TrimNewLines} $1 $1
        ${If} $1 S== "winget"
        ${OrIf} $1 S== "chocolatey"
        ${OrIf} $1 S== "windows_setup"
          StrCpy $InstallMethod $1
        ${Else}
          StrCpy $InstallMethod "unknown"
        ${EndIf}
      ${EndIf}
    ${ElseIf} ${FileExists} "$INSTDIR\bitcoin_safe-*.exe"
      ; A legacy installation without a marker could belong to a package manager.
      StrCpy $InstallMethod "unknown"
    ${Else}
      StrCpy $InstallMethod "windows_setup"
    ${EndIf}
  ${EndIf}
  ClearErrors
FunctionEnd
