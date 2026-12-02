# TransImage

Cross-platform image viewer written in Python using Tkinter and Pillow.

## Getting Started

### Prerequisites
- Python 3.x
- Tkinter (usually included with Python)
- Pillow

### Installation

1. Clone the repository:
   ```bash
   git clone https://github.com/yourusername/TransImage.git
   cd TransImage
   ```

2. Install the required dependencies:
   ```bash
   pip install -r requirements.txt
   ```

### Running the Application

1. Sync dependencies:
   ```bash
   uv sync
   ```

2. Run the application:
   ```bash
   uv run transimage
   ```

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
- Use a clearer toolbar, focused image dialogs, and keyboard-friendly open-image shortcut
- Bindings for opening files (`Ctrl+O` on Windows/Linux, `Cmd+O` on macOS)

## Contributing

Contributions are welcome! Please open an issue or submit a pull request to improve this project.
