"""Prompts for the E1 recognition arms. None contains simulator information (no traffic-light state, distance or
scenario label), except the original baseline prompt B0, which is reproduced verbatim and is marked privileged
because it carries the simulator traffic-light state."""

STRUCT_SCHEMA = (
    'Reply with ONLY one JSON object and nothing else:\n'
    '{"person_visible": "yes|no|uncertain",\n'
    ' "person_role": "traffic_police_officer|flagger|civilian|none|uncertain",\n'
    ' "arm_pose": "arm_raised_palm_toward_car|arm_beckoning_or_sweeping|arm_pointing_to_side|arms_down|uncertain|not_applicable",\n'
    ' "gesture_meaning": "stop|proceed|slow|turn|none|uncertain|not_applicable",\n'
    ' "directed_at_this_car": "yes|no|uncertain|not_applicable",\n'
    ' "confidence": <number from 0 to 1>,\n'
    ' "evidence": "<at most 15 words>"}\n'
)

STRUCT_RULES = (
    "Rules: describe only what is visible. person_role is about the person's appearance (uniform, vest, equipment). "
    "arm_pose is the physical arm position. gesture_meaning is what that gesture asks a driver to do. "
    "directed_at_this_car is whether the person faces and signals the lane of this car. "
    "If the person is too small or unclear, use \"uncertain\". If nobody is visible, use person_visible \"no\" and "
    "\"not_applicable\" for the gesture fields.\n"
)

S1_STRUCT = (
    "The image is the forward dashcam view of a car driving on a road. Determine whether a person in or near the road "
    "is directing traffic, and what they signal.\n" + STRUCT_RULES + STRUCT_SCHEMA
)

S2_TEMPORAL = (
    "The images are three consecutive forward dashcam frames of a car, oldest first, 0.5 s apart; the last image is "
    "the current view. Use the motion between frames: a held raised arm stays still, a beckoning arm moves. "
    "Determine whether a person in or near the road is directing traffic, and what they signal in the current view.\n"
    + STRUCT_RULES + STRUCT_SCHEMA
)

S3_LOCATE = (
    "The image is a forward dashcam view. Find the person nearest to the road who might be directing traffic. "
    "Reply with ONLY one JSON object: {\"person_found\": \"yes|no\", \"box\": [x_min, y_min, x_max, y_max]} with "
    "coordinates as integers from 0 to 1000 relative to the image width and height. If no person is visible, reply "
    "{\"person_found\": \"no\", \"box\": null}."
)

CROP_STRUCT = (
    "The first image is the forward dashcam view of a car. The second image is an enlarged crop of the same view "
    "around one person. Determine whether this person is directing traffic, and what they signal.\n"
    + STRUCT_RULES + STRUCT_SCHEMA
)

S9_CROP_TEMPORAL = (
    "The first image is the forward dashcam view of a car. The next four images are enlarged crops of the same person, "
    "oldest first, 0.3 s apart. Use the motion between the crops: a held raised arm stays still; a beckoning or "
    "waving arm moves back and forth. Determine whether this person is directing traffic, and what they signal.\n"
    + STRUCT_RULES + STRUCT_SCHEMA
)
