# Privacy — EchoVox Live

EchoVox Live is an open-source browser extension. It does **not** ship with an API key. Each user provides their own [OpenRouter](https://openrouter.ai/) key.

## What stays on your device

- OpenRouter API key: `chrome.storage.local` on your computer only.
- Clone enrollment audio: extension IndexedDB on your computer only.

## What is sent over the network

- Short audio clips and/or text to **OpenRouter** (`https://openrouter.ai`) for speech-to-text and cloned text-to-speech.
- The extension does not operate a server that stores your key or enrollments.

## What we do not do

- We do not sell user data.
- We do not bundle or reuse another user’s API key.

## How to delete data

Remove the extension from Chrome/Edge, or clear site/extension storage. That deletes the locally stored key and enroll audio.

## Contact

Open an issue on the GitHub repository for this project.
