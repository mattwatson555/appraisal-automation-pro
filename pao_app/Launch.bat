@echo off
if exist "dist\AAP.exe" (
    start "" "dist\AAP.exe"
) else if exist "AAP.exe" (
    start "" "AAP.exe"
) else (
    echo AAP.exe not found.
    echo Run INSTALL_AND_BUILD.bat first.
    pause
)
