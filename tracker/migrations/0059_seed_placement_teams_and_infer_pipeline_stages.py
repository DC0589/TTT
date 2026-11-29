from django.db import migrations


def seed_placement_teams(apps, schema_editor):
    team_model = apps.get_model("tracker", "PlacementTeam")
    database = schema_editor.connection.alias
    for slug, name, lead_name in (
        ("loki", "Team Loki", "Lokesh"),
        ("ges", "Team GE's", "Gopi"),
        ("dc", "Team DC", "Diwakar"),
    ):
        team_model.objects.using(database).update_or_create(
            slug=slug, defaults={"name": name, "lead_name": lead_name}
        )


def infer_existing_stages(apps, schema_editor):
    user_model = apps.get_model("tracker", "User")
    interview_model = apps.get_model("tracker", "Interview")
    status_model = apps.get_model("tracker", "InterviewStatus")
    mock_session_model = apps.get_model("tracker", "MockInterviewSession")
    database = schema_editor.connection.alias

    user_model.objects.using(database).filter(is_student=True).update(pipeline_stage="learning")
    selected_students = status_model.objects.using(database).filter(
        final_status="selected"
    ).values_list("interview__student_id", flat=True)
    user_model.objects.using(database).filter(
        is_student=True, pk__in=selected_students
    ).update(pipeline_stage="offer")

    interviewed_students = interview_model.objects.using(database).values_list(
        "student_id", flat=True
    ).distinct()
    user_model.objects.using(database).filter(
        is_student=True, pk__in=interviewed_students
    ).exclude(pk__in=selected_students).update(pipeline_stage="interview")

    mock_students = mock_session_model.objects.using(database).values_list(
        "student_id", flat=True
    ).distinct()
    user_model.objects.using(database).filter(
        is_student=True, pk__in=mock_students
    ).exclude(pk__in=interviewed_students).exclude(
        pk__in=selected_students
    ).update(pipeline_stage="mock")


class Migration(migrations.Migration):

    dependencies = [
        ("tracker", "0058_pipeline_stages_teams_and_chat"),
    ]

    operations = [
        migrations.RunPython(seed_placement_teams, migrations.RunPython.noop),
        migrations.RunPython(infer_existing_stages, migrations.RunPython.noop),
    ]
