@echo off
title Ativador do Hyper-V para Windows Home
echo =======================================================
echo Forcando a instalacao dos pacotes ocultos do Hyper-V...
echo =======================================================
echo.

pushd "%~dp0"
dir /b %SystemRoot%\servicing\Packages\*Hyper-V*.mum >hyper-v.txt

for /f %%i in ('findstr /i . hyper-v.txt 2^>nul') do dism /online /norestart /add-package:"%SystemRoot%\servicing\Packages\%%i"

del hyper-v.txt

echo.
echo =======================================================
echo Habilitando o recurso no sistema...
echo =======================================================
echo.
Dism /online /enable-feature /featurename:Microsoft-Hyper-V -All /LimitAccess /ALL

echo.
echo Processo finalizado! O computador precisara ser reiniciado.
pause