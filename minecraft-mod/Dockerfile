FROM gradle:9.8.2-jdk25 AS build
USER root
WORKDIR /project
COPY minecraft-mod/ /project/
COPY config/commands.json /config/commands.json
RUN gradle --no-daemon --max-workers=2 -Dorg.gradle.jvmargs=-Xmx2g test build
FROM scratch
COPY --from=build /project/build/libs/voiceblocks-bridge-0.2.0.jar /voiceblocks-bridge-0.2.0.jar
