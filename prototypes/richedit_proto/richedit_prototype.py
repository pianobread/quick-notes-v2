import sys
import ctypes
import re
from ctypes import wintypes

# Ensure dependencies are installed
try:
    from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, 
                                   QHBoxLayout, QLineEdit, QPushButton, 
                                   QLabel, QComboBox)
    from PySide6.QtGui import QWindow
    import comtypes.client
    from comtypes import IUnknown
except ImportError:
    print("Missing dependencies. Please run: pip install PySide6 comtypes")
    sys.exit(1)


# --- Normalization Layer: Standard LaTeX <-> RichEdit TeX ---

def latex_to_richedit_tex(latex_str: str) -> str:
    """Translates standard LaTeX blocks to the plain-TeX dialect RichEdit expects."""
    if not latex_str:
        return ""
    s = latex_str.strip()
    
    # Convert \begin{pmatrix}... \end{pmatrix} to \pmatrix{...}
    s = re.sub(
        r'\\begin\{pmatrix\}(.*?)\\end\{pmatrix\}',
        lambda m: r'\pmatrix{' + m.group(1).replace(r'\\', r'\cr') + '}',
        s, flags=re.DOTALL
    )
    # Convert \begin{matrix}... \end{matrix} to \matrix{...}
    s = re.sub(
        r'\\begin\{matrix\}(.*?)\\end\{matrix\}',
        lambda m: r'\matrix{' + m.group(1).replace(r'\\', r'\cr') + '}',
        s, flags=re.DOTALL
    )
    # Convert \begin{cases}... \end{cases} to \cases{...}
    s = re.sub(
        r'\\begin\{cases\}(.*?)\\end\{cases\}',
        lambda m: r'\cases{' + m.group(1).replace(r'\\', r'\cr') + '}',
        s, flags=re.DOTALL
    )
    return s

def richedit_tex_to_latex(richedit_str: str) -> str:
    """Translates RichEdit exported TeX dialect back into standard LaTeX."""
    if not richedit_str:
        return ""
    
    s = richedit_str.strip()
    
    # Strip math enclosing delimiters ($$, $, \(, \[, etc.)
    s = s.replace("$$", "").replace("$", "")
    if s.startswith(r"\(") and s.endswith(r"\)") and len(s) >= 4:
        s = s[2:-2].strip()
    elif s.startswith(r"\[") and s.endswith(r"\]") and len(s) >= 4:
        s = s[2:-2].strip()
    
    def _clean_body(b: str) -> str:
        b = b.replace(r'\cr', r'\\').replace('\r', r'\\')
        b = re.sub(r'\\\\+\s*$', '', b.strip())
        return b

    # Safely convert RichEdit matrix/cases structures back to LaTeX environments
    s = re.sub(
        r'\\pmatrix\{(.*?)\}',
        lambda m: r'\begin{pmatrix}' + _clean_body(m.group(1)) + r'\end{pmatrix}',
        s, flags=re.DOTALL
    )
    s = re.sub(
        r'\\matrix\{(.*?)\}',
        lambda m: r'\begin{matrix}' + _clean_body(m.group(1)) + r'\end{matrix}',
        s, flags=re.DOTALL
    )
    s = re.sub(
        r'\\cases\{(.*?)\}',
        lambda m: r'\begin{cases}' + _clean_body(m.group(1)) + r'\end{cases}',
        s, flags=re.DOTALL
    )
    
    # Clean redundant trailing backslashes before \end
    s = re.sub(r'\\\\\s*\\end\{', r'\\end{', s)
    # Convert \thinsp to \,
    s = s.replace(r'\thinsp', r'\,')
    
    return s.strip()


# --- Native RichEdit Control Wrapper ---

class RichEditMathWidget(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setLayout(QVBoxLayout())
        self.layout().setContentsMargins(0, 0, 0, 0)
        
        # 1. Configure Win32 SendMessage signatures
        user32 = ctypes.windll.user32
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.SendMessageW.restype = wintypes.LPARAM
        user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, ctypes.c_void_p]

        # 2. Load the native Win32 library & its COM TypeLib
        ctypes.windll.kernel32.LoadLibraryW("msftedit.dll")
        comtypes.client.GetModule("msftedit.dll")
        from comtypes.gen import tom
        self.tom = tom
        
        # 3. Create the raw Win32 HWND
        self.hwnd = self._create_hwnd()
        
        # 4. Embed HWND into PySide6 via QWindow Container
        self.window = QWindow.fromWinId(self.hwnd)
        self.container = QWidget.createWindowContainer(self.window, self)
        self.layout().addWidget(self.container)
        
        # 5. Attach to the TOM (Text Object Model) interface
        self.doc = self._get_tom_document()
        
        # 6. Set a readable default font size
        self._get_range().Font.Size = 24

    def _create_hwnd(self):
        user32 = ctypes.windll.user32
        
        WS_CHILD = 0x40000000
        WS_VISIBLE = 0x10000000
        ES_MULTILINE = 0x0004
        ES_WANTRETURN = 0x1000
        
        hwnd = user32.CreateWindowExW(
            0, "RICHEDIT50W", "",
            WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_WANTRETURN,
            0, 0, 800, 400,
            int(self.winId()), 0, 
            ctypes.windll.kernel32.GetModuleHandleW(None), None
        )
        
        # Set pure white background (EM_SETBKGNDCOLOR = 0x0443)
        user32.SendMessageW(hwnd, 0x0443, 0, ctypes.c_void_p(0x00FFFFFF))
        return hwnd

    def _get_tom_document(self):
        user32 = ctypes.windll.user32
        EM_GETOLEINTERFACE = 0x043C
        
        # Request OLE Interface from HWND
        pUnk = comtypes.POINTER(IUnknown)()
        res = user32.SendMessageW(self.hwnd, EM_GETOLEINTERFACE, 0, ctypes.cast(ctypes.byref(pUnk), ctypes.c_void_p))
        if not res or not pUnk:
            raise RuntimeError("Failed to obtain IRichEditOle interface.")
        
        # Query for modern ITextDocument2 interface
        doc = pUnk.QueryInterface(self.tom.ITextDocument2)
        
        # Safely enable Math AutoCorrect and Math Alphabetics (e.g., \alpha -> α, a/b -> fraction)
        try:
            doc.SetProperty(self.tom.tomDocMathBuild, self.tom.tomMathAutoCorrect | self.tom.tomMathAlphabetics)
        except Exception:
            pass
            
        return doc

    def _get_range(self, start: int = 0, end: int = None):
        """Helper to safely retrieve an ITextRange spanning document positions."""
        rng = self.doc.Range(start, start)
        if end is None:
            rng.End = rng.StoryLength
        else:
            rng.End = end
        return rng

    def load_latex(self, latex_str: str):
        """Pre-processes LaTeX and commands RichEdit to build up 2D Math."""
        richedit_tex = latex_to_richedit_tex(latex_str)
        
        # Select entire document
        rng = self._get_range()
        rng2 = rng.QueryInterface(self.tom.ITextRange2)
        
        tomTeX = getattr(self.tom, "tomTeX", 0x00000001)
        tomSetTextWithRecovery = 0x00000008
        tomMathBuildUp = 0x00000008
        
        # Insert raw normalized TeX
        rng2.SetText2(tomSetTextWithRecovery | tomTeX, richedit_tex)
        
        # Build it into interactable 2D OMATH structures
        rng_all = self._get_range()
        rng_all2 = rng_all.QueryInterface(self.tom.ITextRange2)
        rng_all2.BuildUpMath(tomMathBuildUp | tomTeX)
        
        # Place cursor at the end
        rng_all.Collapse(0) 

    def get_latex(self) -> str:
        """Retrieves math from RichEdit and post-processes back to standard LaTeX."""
        rng = self._get_range()
        rng2 = rng.QueryInterface(self.tom.ITextRange2)
        
        # tomConvertTeX (0x00200000) instructs RichEdit to export directly in TeX linear format
        tomConvertTeX = getattr(self.tom, "tomConvertTeX", 0x00200000)
        raw_tex = rng2.GetText2(tomConvertTeX)
        
        return richedit_tex_to_latex(raw_tex)


# --- PySide6 Application Window ---

class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("RichEdit TOM2 Math Engine - Quick Notes Prototype")
        self.resize(900, 500)
        self.setLayout(QVBoxLayout())
        
        # 1. Input UI
        input_layout = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.load_btn = QPushButton("Load -> Edit in 2D")
        input_layout.addWidget(QLabel("LaTeX Input:"))
        input_layout.addWidget(self.input_edit)
        input_layout.addWidget(self.load_btn)
        self.layout().addLayout(input_layout)
        
        # Dropdown with representative equations to test translation
        self.test_cases = QComboBox()
        self.test_cases.addItems([
            r"\frac{a^2+b}{\sqrt{x+1}}",
            r"\int_0^\infty e^{-x}\,dx",
            r"\sum_{i=0}^{n} x_i",
            r"\begin{pmatrix} a & b \\ c & d \end{pmatrix}",
            r"\begin{cases} x^2 & x > 0 \\ 0 & x \le 0 \end{cases}"
        ])
        self.layout().addWidget(self.test_cases)
        self.test_cases.currentTextChanged.connect(self.input_edit.setText)
        self.input_edit.setText(self.test_cases.currentText())
        
        # 2. Native Graphical Editor Instance
        self.editor = RichEditMathWidget()
        self.layout().addWidget(self.editor, stretch=1)
        
        # 3. Output UI
        output_layout = QHBoxLayout()
        self.output_edit = QLineEdit()
        self.output_edit.setReadOnly(True)
        self.output_edit.setStyleSheet("background-color: #f0f0f0; color: #333; font-family: Consolas, monospace;")
        self.extract_btn = QPushButton("Extract -> LaTeX Output")
        output_layout.addWidget(QLabel("Extracted LaTeX:"))
        output_layout.addWidget(self.output_edit)
        output_layout.addWidget(self.extract_btn)
        self.layout().addLayout(output_layout)
        
        # Button connections
        self.load_btn.clicked.connect(self.on_load)
        self.extract_btn.clicked.connect(self.on_extract)
        
        # Load initial equation automatically
        self.on_load()
        
    def on_load(self):
        self.editor.load_latex(self.input_edit.text())
        # Automatically extract to verify bidirectional consistency
        self.on_extract()
        
    def on_extract(self):
        out = self.editor.get_latex()
        self.output_edit.setText(out)

if __name__ == '__main__':
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    
    window = MainWindow()
    window.show()
    sys.exit(app.exec())