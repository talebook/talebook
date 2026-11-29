# escape=`
ARG WINDOWS_BASE=mcr.microsoft.com/windows:10.0.17763.8276
FROM ${WINDOWS_BASE}

WORKDIR C:/talebook
COPY calibre/ C:/calibre/
COPY dependencies/ C:/talebook/dependencies/
COPY webserver/ C:/talebook/webserver/
COPY server.py start.py start.ps1 C:/talebook/

EXPOSE 8080
ENTRYPOINT ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "C:\\talebook\\start.ps1"]
