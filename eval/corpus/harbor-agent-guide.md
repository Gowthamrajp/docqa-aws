# Harbor Endpoint Agent: Administrator Guide

## 1 Overview
Harbor is a small program that runs on company laptops and servers. It watches for suspicious activity, applies the security policy, and reports to the Harbor console. This guide is for the administrators who install it, update it and find out why a device has gone quiet.
The agent works without a network connection. It keeps applying the last policy it received and stores its events on the device until it can reach the console again. Events are kept for 14 days on the device. After that, the oldest events are deleted first.

## 2 Requirements
### 2.1 Supported systems
The agent runs on Windows 10 version 22H2 and later, Windows 11, Windows Server 2019 and later, and macOS 14 and later. Linux support is a separate product and is not covered by this guide.
Each device needs 2 GB of free disk space and 512 MB of free memory. The agent uses about 1 percent of the processor when idle and up to 20 percent during a full scan.
### 2.2 Network ports
The agent always starts the connection. Nothing needs to be opened for incoming traffic on the device. The firewall must allow these outgoing connections.
| Port | Protocol | Used for |
|---|---|---|
| 8443 | TCP | Policy, events and commands from the console |
| 443 | TCP | Downloads of agent updates |
| 123 | UDP | Time, which must be within 5 minutes of the console |
A proxy that opens TLS traffic will break the connection on port 8443, because the agent accepts only the certificate of the console. Add the console address to the proxy's bypass list.

## 3 Installing the agent
### 3.1 Windows
Run the installer as an administrator. For a silent installation, use msiexec with the options /qn and TOKEN, where TOKEN is the enrolment token of the device group. Tokens expire 30 days after they are created.
The service is called HarborAgent and starts automatically. A restart of the device is not needed after a first installation. It is needed after an upgrade from version 4 to version 5, because the driver changes.
### 3.2 macOS
Install the package and then allow the system extension under Privacy and Security. Without this approval the agent runs but cannot block anything, and the console shows the device as Limited. Use a device management profile to approve the extension on many Macs at once.
### 3.3 Checking the installation
A new device appears in the console within 10 minutes. If it does not, run harborctl status on the device. The line Connection should say Connected, and the line Policy should show a version number and not None.

## 4 Policies
### 4.1 How a policy reaches a device
The agent asks the console for a new policy every 15 minutes. An administrator can send a policy at once with the button Push now. A device that is switched off receives the policy when it is next online.
When a device belongs to more than one group, the policy with the lowest priority number wins. Policies are never merged.
### 4.2 Detection mode and blocking mode
A new policy starts in detection mode. The agent then records what it would have blocked, but blocks nothing. We recommend 14 days in detection mode before switching to blocking mode.
### 4.3 Exclusions
An exclusion stops the agent from scanning a file, a folder or a process. Excluding a whole drive is not allowed. Every exclusion needs a reason and an end date no more than 90 days away.

## 5 Updates
The console offers two update channels. The stable channel gets a new version about once a month. The early channel gets it two weeks before. Put a small test group on the early channel.
An update is installed within a maintenance window, which is 02:00 to 04:00 local time unless you change it. A device that misses three windows in a row installs the update the next time it starts.
An agent that is more than three versions behind loses support, and the console marks it as Outdated.

## 6 Finding faults
### 6.1 Where the logs are
On Windows the logs are in C:\ProgramData\Harbor\Logs. On macOS they are in /Library/Logs/Harbor. The newest file is agent.log. A file is closed at 50 MB, and the agent keeps the last 5 files.
Set the log level to Debug only while you look for a fault. It returns to Info by itself after 24 hours.
### 6.2 Error codes
| Code | Meaning | What to do |
|---|---|---|
| E101 | The console name cannot be found | Check DNS |
| E102 | The connection was refused | Check that port 8443 is open |
| E103 | The certificate is not trusted | Look for a proxy that opens TLS traffic |
| E204 | The enrolment token has expired | Create a new token and enrol again |
| E310 | The policy could not be read | Push the policy again |
### 6.3 A device shows as Offline
The console marks a device as Offline when it has not reported for 60 minutes. First check whether the device is switched on and has a network connection. Then check that the HarborAgent service is running, and read agent.log for error codes E101 to E103.
A wrong clock is a common cause. If the time is more than 5 minutes off, the secure connection fails, and the log shows E103 even though the certificate is fine.

## 7 Removing the agent
Removing the agent needs the uninstall password of the group, so that malware or a user cannot remove it. The password is shown in the console to administrators only. Every removal is written to the audit log, which is kept for 1 year.
When a laptop is lost, use Isolate instead. An isolated device can talk only to the console. Isolation ends when an administrator releases the device.
