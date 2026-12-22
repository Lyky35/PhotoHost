"""Entry point: python -m app"""

from .config import HOST, PORT


def main():
    from .server import create_app

    app = create_app()
    try:
        from waitress import serve
    except ImportError:
        print("waitress not installed, falling back to Flask dev server")
        app.run(host=HOST, port=PORT, threaded=True)
        return
    print(f"PhotoHost listening on http://{HOST}:{PORT}")
    serve(app, host=HOST, port=PORT, threads=8)


if __name__ == "__main__":
    main()