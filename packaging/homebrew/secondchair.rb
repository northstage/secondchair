class Secondchair < Formula
  desc "Local-first live assistant for calls and meetings"
  homepage "https://secondchair.northstage.io"
  url "https://github.com/northstage/secondchair/releases/download/v0.3.1/secondchair-0.3.1.tar.gz"
  sha256 "e273b1976db4a1085573bbb02f46c509cc5b21c0754cd409e6b721b7f852b12e"
  license "Apache-2.0"

  depends_on arch: :arm64
  depends_on :macos
  depends_on "python@3.12"

  def install
    venv = libexec/"venv"
    system Formula["python@3.12"].opt_bin/"python3.12", "-m", "venv", venv
    system venv/"bin/pip", "install", "--quiet", ".[stt-mac]"
    system "swift", "build", "--disable-sandbox", "-c", "release", "--package-path", "native/tap"
    system "swift", "build", "--disable-sandbox", "-c", "release", "--package-path", "native/screen"
    libexec.install "native/tap/.build/release/secondchair-tap"
    libexec.install "native/screen/.build/release/secondchair-screen"
    bin.install_symlink venv/"bin/secondchair"
  end

  service do
    run [opt_bin/"secondchair", "serve", "--source", "tap", "--stt", "mlx", "--provider", "claude-cli", "--language", "en"]
    keep_alive true
    log_path var/"log/secondchair.log"
    error_log_path var/"log/secondchair.log"
  end

  def caveats
    <<~EOS
      Live answers use your own Claude login: run `claude` and type /login.
      Start it from your own desktop session, open http://127.0.0.1:8765, accept the
      consent dialog and press Start. Tell everyone on a call that it is transcribed.
    EOS
  end

  test do
    assert_match "secondchair", shell_output("#{bin}/secondchair --help")
  end
end
