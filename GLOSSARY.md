# Mobile web development

Developers and agents use a mobile device to try changes to a web app and check how it behaves on that device.

## Language

**Mobile preview**:
A working version of a web app or prototype that someone can open on a mobile device while development continues on the host.
_Avoid_: Device test, deployment

**Preview session**:
The period during which a particular mobile preview is available at its own address. Several agents can work with the same session over successive turns.
_Avoid_: Agent turn, browser session

**Preview address**:
The URL someone opens on a device to reach a mobile preview. It can be reused across preview sessions.
_Avoid_: Session ID

**Preview capability**:
A feature available in a particular preview session, such as automatic reload. Two sessions for the same app may have different capabilities.
_Avoid_: Requirement

**Standalone prototype**:
An interactive design that someone can try independently of the app it may later become part of.
_Avoid_: Screenshot, mockup

**Device test**:
A check of how a page behaves on a physical device. A device test can use a mobile preview or any other page the device can reach.
_Avoid_: Preview

**Preview data**:
An isolated set of application data that a person or agent can create, change and delete while trying a preview.
_Avoid_: Sample content, live data

**Baseline**:
A known state of the preview data from which a device test can be repeated.
_Avoid_: Current state
