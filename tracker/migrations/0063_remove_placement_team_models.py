from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("tracker", "0062_alter_interviewround_status"),
    ]

    operations = [
        migrations.DeleteModel(
            name="TeamChatMessage",
        ),
        migrations.DeleteModel(
            name="StudentTeamAssignment",
        ),
        migrations.DeleteModel(
            name="PlacementTeam",
        ),
    ]
