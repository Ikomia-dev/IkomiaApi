# Configuration file for the Sphinx documentation builder.
#
# This file only contains a selection of the most common options. For a full
# list see the documentation:
# https://www.sphinx-doc.org/en/master/usage/configuration.html

# -- Path setup --------------------------------------------------------------

# If extensions (or modules to document with autodoc) are in another directory,
# add these directories to sys.path here. If the directory is relative to the
# documentation root, use os.path.abspath to make it absolute, like shown here.
#
import hashlib
import importlib.util
import os
import sys
sys.path.insert(0, os.path.abspath('../..'))

# -- Project information -----------------------------------------------------

project = 'Ikomia API'
copyright = '2025, Ikomia SAS'
author = 'Ludovic Barusseau'

# The full version, including alpha/beta/rc tags
version = '0.15.0'


# -- General configuration ---------------------------------------------------

# Add any Sphinx extension module names here, as strings. They can be
# extensions coming with Sphinx (named 'sphinx.ext.*') or your custom
# ones.
extensions = [
    'sphinx.ext.autodoc',
    'sphinx.ext.autosummary',
    'sphinx.ext.coverage',
    'sphinx.ext.napoleon',
    'sphinx.ext.autosectionlabel',
    'sphinx_copybutton',
    'sphinx_inline_tabs',
    'myst_parser',
    'sphinxcontrib.mermaid'
]

# Add any paths that contain templates here, relative to this directory.
templates_path = ['_templates']

# List of patterns, relative to source directory, that match files and
# directories to ignore when looking for source files.
# This pattern also affects html_static_path and html_extra_path.
exclude_patterns = []


# -- Options for HTML output -------------------------------------------------

# The theme to use for HTML and HTML Help pages.  See the documentation for
# a list of builtin themes.
#
html_theme = 'furo'

# Add any paths that contain custom static files (such as style sheets) here,
# relative to this directory. They are copied after the builtin static files,
# so a file named "default.css" will overwrite the builtin "default.css".
html_static_path = ['_static']

# html_css_files = ['ikomia.css', ]

html_logo = '_static/app.png'

# Section labels are prefixed by the document name ("getting_started:Installation"), so that headings with the same
# title in different documents don't clash
autosectionlabel_prefix_document = True

# MyST: anchors for headings up to level 3, so that Markdown links like page.md#section-title resolve
myst_heading_anchors = 3

# Auto-summary ON/OFF
autosummary_generate = False

# Optional dependencies imported by documented modules: replaced by mock modules when they are not installed, so that
# the documentation builds without them (installed packages are left alone).
autodoc_mock_imports = [
    module
    for module in ("torch", "torchvision", "PyQt6")
    if importlib.util.find_spec(module) is None
]

# Style customization - Alabaster
html_theme_options = {
    "light_css_variables": {
        # "color-sidebar-caption-text": "#CC5A20",
        # "font-stack": "_static/Avenue Mono.woff2", # Regular text
        # "font-stack--monospace": "_static/n27-regular-webfont.ttf", # Code blocks + inline code
    },
}

pygments_style = "friendly"
pygments_dark_style = "native"


# -- Sidebar of incremental builds -------------------------------------------
# Every page shows the whole toctree in its sidebar (furo), but an incremental build (make html, sphinx-autobuild)
# only writes the pages whose source changed: after adding a page to a toctree, or renaming one, the other pages
# would keep their old sidebar. When the toctree structure changed since the previous build, write every page
# again (they are not read again, so this stays fast).

def _toctree_fingerprint(env) -> str:
    entries = []
    for docname in sorted(env.toctree_includes):
        toc = env.tocs.get(docname)
        entries.append((docname, tuple(env.toctree_includes[docname]), str(toc) if toc is not None else ""))
    included = sorted({doc for includes in env.toctree_includes.values() for doc in includes})
    titles = [(doc, env.titles[doc].astext() if doc in env.titles else "") for doc in included]
    return hashlib.sha256(repr((entries, titles)).encode()).hexdigest()


def _write_all_if_toctree_changed(app, env):
    fingerprint = _toctree_fingerprint(env)
    previous = getattr(env, "ikomia_toctree_fingerprint", None)
    env.ikomia_toctree_fingerprint = fingerprint
    if fingerprint != previous:
        return sorted(env.found_docs)
    return []


def setup(app):
    app.connect("env-updated", _write_all_if_toctree_changed)
