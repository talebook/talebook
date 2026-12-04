# escape=`
ARG WINDOWS_BASE
FROM ${WINDOWS_BASE}

WORKDIR C:/talebook
LABEL org.opencontainers.image.source="https://github.com/talebook/talebook"
COPY calibre/ C:/calibre/
COPY nginx/ C:/nginx/
COPY ffmpeg/ C:/talebook/ffmpeg/
COPY dependencies/ C:/talebook/dependencies/
COPY frontend/ C:/talebook/app/
COPY webserver/ C:/talebook/webserver/
COPY upgrade/ C:/talebook-upgrade/
COPY server.py start.py start.ps1 voicebook.py nginx.conf frontend.conf C:/talebook/

EXPOSE 8080
ENTRYPOINT ["powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "C:\\talebook\\start.ps1"]
