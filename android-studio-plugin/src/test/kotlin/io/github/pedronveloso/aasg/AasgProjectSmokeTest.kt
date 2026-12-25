package io.github.pedronveloso.aasg

import com.intellij.psi.util.PsiTreeUtil
import com.intellij.testFramework.fixtures.LightJavaCodeInsightFixtureTestCase
import java.nio.file.Files
import java.nio.file.Path
import org.jetbrains.kotlin.psi.KtClass
import org.jetbrains.yaml.psi.YAMLScalar

/** Optional real-source smoke test; the project is read and never modified. */
class AasgProjectSmokeTest : LightJavaCodeInsightFixtureTestCase() {
    fun testProjectCapture() {
        val root = Path.of(requiredProperty("smokeProject"))
        val qualifiedName = requiredProperty("smokeClass")
        // Nested classes use JVM notation (Outer$Nested) and live in the outer class's file.
        val outerName = qualifiedName.substringBefore('$')
        val packageName = outerName.substringBeforeLast('.')
        val fileName = "${outerName.substringAfterLast('.')}.kt"
        val className = qualifiedName.substringAfterLast('.').substringAfterLast('$')
        val source = root.resolve("app/src/androidTest/java/${outerName.replace('.', '/')}.kt")
        myFixture.addFileToProject(
            "androidTest/${packageName.replace('.', '/')}/$fileName",
            Files.readString(source),
        )
        val file =
            myFixture.configureByText("aasg.yaml", Files.readString(root.resolve("aasg.yaml")))
        val references =
            PsiTreeUtil.findChildrenOfType(file, YAMLScalar::class.java)
                .flatMap { it.references.filterIsInstance<AndroidReference>() }
                .filter { it.className == qualifiedName }
        assertTrue("Project YAML must reference $qualifiedName", references.isNotEmpty())
        for (reference in references) {
            val target = reference.resolve()
            assertInstanceOf(target, KtClass::class.java)
            assertEquals(className, (target as KtClass).name)
            assertEquals(fileName, target.containingFile.name)
        }
    }

    private fun requiredProperty(name: String) =
        requireNotNull(System.getProperty(name)) { "Missing smoke test property: $name" }
}
