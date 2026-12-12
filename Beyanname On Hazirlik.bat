@echo off
rem Konsolsuz açılış (12.12.2026): pythonw + baslat.pyw (tek kopya kilidi, açılış hatası ileti kutusuyla gösterilir).
rem Bu pencere hemen kapanır; program kapanınca geride komut penceresi kalmaz.
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw -X utf8 "%~dp0baslat.pyw" & exit /b 0)
rem pythonw bulunamazsa eski yol (konsollu)
chcp 65001 >nul
python -X utf8 "%~dp0onhazirlik.py"
if errorlevel 1 pause
