"""Create one in-app reminder for each scheduled appointment due tomorrow."""

from datetime import date, timedelta

from app import db


def create_appointment_reminders():
    tomorrow = date.today() + timedelta(days=1)
    conn = db()
    cur = conn.cursor(dictionary=True)
    cur.execute(
        """SELECT appointment_id, patient_id, appt_date, appt_time
           FROM appointments
           WHERE appt_date=%s AND status='Scheduled'""",
        (tomorrow,),
    )
    appointments = cur.fetchall()
    created = 0
    try:
        for appointment in appointments:
            cur.execute(
                "INSERT IGNORE INTO appointment_reminders (appointment_id) VALUES (%s)",
                (appointment["appointment_id"],),
            )
            if cur.rowcount:
                cur.execute(
                    """INSERT INTO notifications (patient_id, category, message, appointment_id)
                       VALUES (%s, 'appointment_reminder', %s, %s)""",
                    (
                        appointment["patient_id"],
                        "Reminder: appointment #{} is tomorrow at {}.".format(
                            appointment["appointment_id"], appointment["appt_time"]
                        ),
                        appointment["appointment_id"],
                    ),
                )
                created += 1
        conn.commit()
        return created
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    print("Created {} appointment reminder(s).".format(create_appointment_reminders()))
