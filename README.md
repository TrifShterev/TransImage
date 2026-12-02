# TransImage

Cross-platform image viewer written in Python using Tkinter and Pillow.

## Getting Started

### Prerequisites
- Python 3.11 or newer
- Tkinter (usually included with Python)
- Optional microphone for voice recording

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/yourusername/TransImage.git
   cd TransImage
   ```

2. Sync dependencies:
   ```bash
   uv sync
   ```

### Running the Application

Run the application:
```bash
uv run transimage
```

Set `OPENROUTER_API_KEY` in `.env` to use video generation.
Video generation uses `MODEL_GENERATE_VIDEO` when configured and defaults to
`heygen/heygen-video-1` for text-to-video, image-to-video, and video-to-video.
Video-to-video takes a publicly accessible HTTPS link; the link is sent to the
model as a video reference, not downloaded or embedded by TransImage. The video
must be hosted somewhere the model can access. Image-to-video and video-to-video
also support optional voice recorded in the app or selected from a WAV, MP3, or
WebM file. Selected voice audio can be played back or removed before generation.
Optional microphone recording uses the system's default input device. On Linux,
install the PortAudio runtime package provided by your distribution if the
microphone cannot be opened. Grant microphone access to TransImage when the OS
requests it.

### Build a Windows executable

On Windows, build a standalone executable with:

```powershell
uv sync
uv run pyinstaller --noconfirm --clean --onefile --windowed --name TransImage --paths src src\transimage\__main__.py
```

The executable is created at `dist\TransImage.exe`. The `.env` file and API key are not bundled; configure `OPENROUTER_API_KEY` separately to use AI features.

### Running Tests

```bash
uv run pytest
```

## Features
- Open and display images across platforms (Windows, macOS, Linux)
- Maintain aspect ratio and fit the image to the window
- Modify an image using multiple reference images with the existing `meta/muse-image` model
- Generate videos from text, an open image, or a publicly accessible video link; add optional recorded or WAV/MP3/WebM voice audio to image/video-to-video
- Use a clearer toolbar, focused image dialogs, and keyboard-friendly open-image shortcut
- Bindings for opening files (`Ctrl+O` on Windows/Linux, `Cmd+O` on macOS)

## Contributing

Contributions are welcome! Please open an issue or submit a pull request to improve this project.
