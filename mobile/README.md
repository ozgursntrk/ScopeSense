# ScopeSense for Android

The student app uses the same REST endpoints as the browser. The default server is http://127.0.0.1:8471 and requires USB reverse forwarding on a physical phone. The PC hosts ngspice, the database, LTspice and the AI models. Use a local demo account. The app keeps its access token in memory.

Run `flutter pub get`, `flutter analyze`, `flutter test` and `flutter build apk --release` with Java 21 and Android SDK 36. See the root README for the installed toolchain and USB setup. The release variant uses a development signing key and is for sideloaded testing only.
