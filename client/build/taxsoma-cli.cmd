@echo off
rem taxsoma command line on Windows: taxsoma.exe is a window program without a console;
rem "start /wait /b" keeps it on this console and passes its exit code back (see cli.py).
rem   taxsoma-cli hilfe
rem   taxsoma-cli kap --paths C:\Belege\bank.pdf --dry-run
start "" /wait /b "%~dp0taxsoma.exe" %*
exit /b %ERRORLEVEL%
