@echo off
cd /d "%~dp0"
py zero_dte.py >> zero_dte_log.txt 2>&1
