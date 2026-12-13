"""The entire application. Contains the routes of the app."""

from secrets import token_hex

import sys
from functools import wraps
from typing import Any, Callable, cast

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
)
from flask.typing import ResponseReturnValue
from markupsafe import escape
from werkzeug.exceptions import BadRequest, Forbidden, NotFound

import comments
import db
import recipes
from config import SECRET_KEY
from exceptions import UserInputError
from recipes import get_all_categories, get_all_recipes
from users import (
    check_login,
    create_user,
    delete_user,
    get_user_profile,
    update_user_bio,
)

app = Flask(__name__)
app.secret_key = SECRET_KEY

# This allows the use of a zip filter like
# {% for val1, val2 in list1|zip(list2) %}
# which translates to
# for val1, val2 in zip(list1, list2):
# This is used at least once to combine recipes and categories.
app.jinja_env.filters["zip"] = zip

# Test if database exists.
try:
    with open("database.db", "rb") as file:
        ...
except FileNotFoundError as e:
    print("Database not found. Create a database at {e.filename}")
    print("You can do this by running in console:")
    print(f"sqlite3 {e.filename} < schema.sql")
    sys.exit()

db.init_app(app)


@app.errorhandler(400)
def handle_bad_request(error: BadRequest) -> ResponseReturnValue:
    """Render a friendly page for bad requests."""
    return (
        render_template("error.html", error=error),
        400,
    )


@app.errorhandler(403)
def handle_forbidden(error: Forbidden) -> ResponseReturnValue:
    """Render a friendly page when access is forbidden."""
    return render_template("error.html", error=error), 403


@app.errorhandler(404)
def handle_not_found(error: NotFound) -> ResponseReturnValue:
    """Render a friendly page when a page cannot be found."""
    return render_template("error.html", error=error), 404


def require_login(f: Callable[..., Any]) -> Callable[..., Any]:
    """Wraps the given route such that the user must be logged in to access it."""

    @wraps(f)
    def decorated_function(*args: Any, **kwargs: Any) -> Any:
        if session.get("user_id") is None:
            flash("FAILURE: Login required!")
            return redirect("/")
        return f(*args, **kwargs)

    return decorated_function


def check_csrf() -> None:
    """Check if session CSRF token matches the request. Fail if not."""
    form_token = request.form.get("csrf_token")
    if form_token != session["csrf_token"]:
        abort(403)


def validate_recipe_input(title: str, content: str) -> str | None:
    """Return all recipe input validation errors, if any."""
    errors = []
    if len(title) < 4 or len(title) > 200:
        errors.append("Title must be between 4 and 200 characters long!")
    if len(content) < 4:
        errors.append("Content is too short!")
    if len(content) > 10000:
        errors.append("Content must be 10000 characters or fewer!")
    return " ".join(errors) if errors else None


def validate_comment_content(content: str) -> str | None:
    """Return a comment content validation error, if any."""
    if not content:
        return "Comment is empty!"
    if len(content) > 2000:
        return "Comment must be 2000 characters or fewer!"
    return None


def validate_username(username: str) -> str | None:
    """Return all username input validation errors, if any."""
    errors = []

    if len(username) > 32:
        errors.append("Username is too long!")

    if len(username) < 4:
        errors.append("Username is too short!")

    return " ".join(errors) if errors else None


def get_user_id() -> int:
    """Return the current user id from the session."""
    user_id = session.get("user_id")
    if user_id is None:
        abort(403)
    return cast(int, user_id)


@app.route("/")
def index() -> str:
    """Return the index of the webapp."""
    recipes_, categories = get_all_recipes()
    return render_template(
        "index.html",
        recipes=recipes_,
        all_categories=get_all_categories(),
        categories=categories,
    )


@app.route("/search", methods=["GET"])
def search() -> ResponseReturnValue:
    """Display search results for recipes with a query given by a request argument."""
    # will abort() if doesn't exist
    query = request.args.get("q", "")
    if len(query) > 200:
        flash("FAILURE: Search query must be 200 characters or fewer!")
        return render_template(
            "search.html",
            recipes=[],
            all_categories=get_all_categories(),
            categories=[],
            have_searched=True,
        )

    categories = request.args.getlist("categories")
    recipes_, categories_ = recipes.search_recipe(query, categories)
    # This is just so we can show something if the search returns nothing.
    have_searched = request.args.get("have_searched") is not None

    return render_template(
        "search.html",
        recipes=recipes_,
        all_categories=get_all_categories(),
        categories=categories_,
        have_searched=have_searched,
    )


@app.route("/recipe/<int:recipe_id>")
def show_recipe(recipe_id: int) -> str:
    "Return detailed information about a recipe."
    recipe, categories = recipes.get_recipe(recipe_id)
    if not recipe:
        abort(404)
    comment_list = comments.get_comments(recipe_id)
    return render_template(
        "recipe.html",
        recipe=recipe,
        comments=comment_list,
        recipe_categories=categories,
        all_categories=get_all_categories(),
    )


@app.route("/user/<int:target_user_id>", methods=["GET"])
def display_user(target_user_id: int) -> str:
    """Display user information."""
    profile = get_user_profile(target_user_id)
    if profile is None:
        abort(404)
    username, bio = profile

    user_id = session.get("user_id", None)
    recipes_, categories = recipes.get_user_recipes(target_user_id)
    total_score, post_count = recipes.get_user_statistics(target_user_id)
    return render_template(
        "user.html",
        username=username,
        bio=bio,
        total_score=total_score,
        post_count=post_count,
        recipes=recipes_,
        all_categories=get_all_categories(),
        categories=categories,
        user_id=user_id,
        target_user_id=target_user_id,
    )


@app.route("/register", methods=["GET", "POST"])
def register() -> ResponseReturnValue:
    """Handle user registration. If accessed with GET, render the form.
    If accessed with POST, do the database operation to register."""
    if request.method == "GET":
        return render_template("register.html")
    username = request.form["username"]
    password1 = request.form["password1"]
    password2 = request.form["password2"]
    if password1 != password2:
        flash("FAILURE: Passwords do not match!")
        return render_template("register.html")

    username = username.strip()
    validation_error = validate_username(username)

    if len(password1) > 128:
        validation_error = validation_error or ""
        validation_error += " Passwords must be 128 characters or fewer!"

    if validation_error is not None:
        flash(f"FAILURE: {validation_error}")
        return render_template("register.html")

    try:
        create_user(username, password1)
    except UserInputError:
        flash("FAILURE: Username is taken!")
        return render_template("register.html")

    flash("SUCCESS: User registered!")
    return redirect("/")


@app.route("/login", methods=["POST"])
def login() -> ResponseReturnValue:
    """Log the user in by adding their user_id to the session if
    the username and password match."""
    username = request.form["username"]
    password = request.form["password"]
    if len(username) > 32 or len(password) > 128:
        flash("FAILURE: Wrong username or password!")
        return index()

    username = escape(username)
    if user_id := check_login(username, password):
        session["username"] = username
        session["user_id"] = user_id
    else:
        flash("FAILURE: Wrong username or password!")
        return index()

    session["csrf_token"] = token_hex(16)

    flash("SUCCESS: User logged in!")
    return redirect("/")


@app.route("/logout", methods=["POST"])
@require_login
def logout() -> ResponseReturnValue:
    """Clear the session."""
    check_csrf()
    session.clear()
    return redirect("/")


@app.route("/delete_account", methods=["GET", "POST"])
@require_login
def delete_account() -> ResponseReturnValue:
    """Confirm account deletion, then delete the current user's account."""
    if request.method == "GET":
        return render_template("confirm_delete_account.html", user_id=get_user_id())

    check_csrf()
    delete_user(get_user_id())
    session.clear()
    flash("SUCCESS: Account deleted.")
    return redirect("/")


@app.route("/edit_bio", methods=["POST"])
@require_login
def edit_bio() -> ResponseReturnValue:
    """Update the current user's bio."""
    check_csrf()
    user_id = get_user_id()
    bio = request.form.get("bio", "")
    if len(bio) > 500:
        flash("FAILURE: Bio must be 500 characters or fewer!")
        return display_user(user_id)

    update_user_bio(user_id, bio.strip())
    flash("SUCCESS: Bio updated.")
    return redirect(f"/user/{user_id}")


@app.route("/create_recipe", methods=["GET", "POST"])
@require_login
def create_recipe() -> ResponseReturnValue:
    """Render the recipe form or create a recipe from its submission."""
    if request.method == "GET":
        return render_template(
            "create_recipe.html",
            all_categories=recipes.get_all_categories(),
        )

    check_csrf()
    raw_content = request.form["content"].strip()
    raw_title = request.form["title"].strip()
    user_id = get_user_id()
    categories = request.form.getlist("categories[]")

    validation_error = validate_recipe_input(raw_title, raw_content)
    if validation_error:
        flash(f"FAILURE: {validation_error}")
        return render_template(
            "create_recipe.html",
            all_categories=recipes.get_all_categories(),
        )

    content = escape(raw_content)
    title = escape(raw_title)
    recipes.add_recipe(content, title, user_id, categories)
    flash("SUCCESS: Recipe created!")
    return redirect("/")


@app.route("/edit_recipe/<int:recipe_id>", methods=["GET", "POST"])
@require_login
def edit_recipe(recipe_id: int) -> ResponseReturnValue:
    """If the request method is GET, render a form for editing a recipe.
    If the method is POST replace the given recipe by a new one given by the form."""

    recipe, categories = recipes.get_recipe(recipe_id)
    user_id = get_user_id()

    if not recipe:
        flash("FAILURE: No such recipe!")
        return redirect(request.referrer or "/")

    if user_id != recipe["user_id"]:
        flash("FAILURE: No access!")
        return redirect(request.referrer or "/")

    if request.method == "GET":
        return render_template(
            "edit_recipe.html",
            recipe=recipe,
            recipe_categories=categories,
            selected_categories=[category[0] for category in categories],
            all_categories=recipes.get_all_categories(),
        )

    check_csrf()
    content = request.form["content"].strip()
    title = request.form["title"].strip()
    validation_error = validate_recipe_input(title, content)
    if validation_error:
        flash(f"FAILURE: {validation_error}")
        return render_template(
            "edit_recipe.html",
            recipe=recipe,
            recipe_categories=categories,
            selected_categories=[category[0] for category in categories],
            all_categories=recipes.get_all_categories(),
        )

    categories = request.form.getlist("categories[]")
    recipes.edit_recipe(recipe_id, content, title, categories)

    return redirect(f"/recipe/{recipe_id}")


@app.route("/delete_recipe/<int:recipe_id>", methods=["GET", "POST"])
@require_login
def delete_recipe(recipe_id: int) -> ResponseReturnValue:
    """Confirm and delete the given recipe."""
    user_id = get_user_id()
    recipe, _ = recipes.get_recipe(recipe_id)
    if not recipe:
        flash("FAILURE: No such recipe found!")
        return redirect(request.referrer or "/")
    if user_id != recipe["user_id"]:
        flash("FAILURE: No access!")
        return redirect(request.referrer or "/")

    if request.method == "GET":
        return render_template("confirm_delete_recipe.html", recipe=recipe)

    check_csrf()
    recipes.delete_recipe(recipe_id)
    flash("SUCCESS: Recipe deleted.")
    return redirect("/")


@app.route("/vote_recipe/<int:recipe_id>", methods=["POST"])
@require_login
def vote_recipe(recipe_id: int) -> ResponseReturnValue:
    """Either upvote or downvote the given recipe according to a form."""
    check_csrf()
    vote_type = request.form["vote"]
    if vote_type not in ("upvote", "downvote"):
        flash("FAILURE: Invalid vote type!")
        return redirect(request.referrer or "/")

    user_id = get_user_id()
    recipes.add_recipe_vote(recipe_id, user_id, vote_type)
    return redirect(request.referrer or "/")


@app.route("/new_comment", methods=["POST"])
@require_login
def new_comment() -> ResponseReturnValue:
    """Add a comment under a recipe according to a form."""
    check_csrf()
    try:
        recipe_id = int(request.form["recipe_id"])
    except ValueError:
        flash("ERROR: Invalid recipe ID.")
        return redirect(request.referrer or "/")
    recipe, _ = recipes.get_recipe(recipe_id)
    if not recipe:
        flash("ERROR: Invalid recipe ID.")
        return redirect(request.referrer or "/")

    content = request.form["content"].strip()
    validation_error = validate_comment_content(content)
    if validation_error:
        flash(f"FAILURE: {validation_error}")
        return show_recipe(recipe_id)

    user_id = get_user_id()

    comments.add_comment(recipe_id, user_id, content)
    return redirect(f"/recipe/{recipe_id}")


@app.route("/edit_comment/<int:comment_id>", methods=["GET", "POST"])
@require_login
def edit_comment(comment_id: int) -> ResponseReturnValue:
    """If the request method is GET, render a form for editing a comment.
    If the method is POST replace the given comment by a new one given by the form."""
    comment = comments.get_comment(comment_id)
    if comment is None:
        flash("FAILURE: No such comment!")
        return redirect(request.referrer or "/")

    user_id = get_user_id()
    if user_id != comment["user_id"]:
        flash("FAILURE: No access!")
        return redirect(request.referrer or "/")
    if request.method == "GET":
        return render_template("edit_comment.html", comment=comment)

    check_csrf()
    content = request.form["content"].strip()
    validation_error = validate_comment_content(content)
    if validation_error:
        flash(f"FAILURE: {validation_error}")
        return render_template("edit_comment.html", comment=comment)

    comments.edit_comment(comment_id, content)
    comment_recipe = comment["recipe_id"]
    return redirect(f"/recipe/{comment_recipe}")


@app.route("/delete_comment/<int:comment_id>", methods=["POST"])
@require_login
def delete_comment(comment_id: int) -> ResponseReturnValue:
    """Delete the given comment."""
    check_csrf()
    user_id = get_user_id()
    comment = comments.get_comment(comment_id)

    if not comment:
        flash("FAILURE: No such comment!")
        return redirect(request.referrer or "/")
    if user_id != comment["user_id"]:
        flash("FAILURE: No access!")
        return redirect(request.referrer or "/")

    comments.delete_comment(comment_id)
    return redirect(request.referrer or "/")


@app.route("/vote_comment/<int:comment_id>", methods=["POST"])
@require_login
def vote_comment(comment_id: int) -> ResponseReturnValue:
    """Either upvote or downvote the given comment according to a form."""
    check_csrf()
    vote_type = request.form["vote"]
    if vote_type not in ("upvote", "downvote"):
        flash("FAILURE: Invalid vote type!")
        return redirect(request.referrer or "/")

    user_id = get_user_id()
    comments.add_comment_vote(comment_id, user_id, vote_type)

    return redirect(request.referrer or "/")
